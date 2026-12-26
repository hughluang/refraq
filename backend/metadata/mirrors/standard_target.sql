-- The Runtime can only advance its own Source binding. A retry must recover
-- the same committed fence, including after observing a lost response.
CREATE OR REPLACE FUNCTION source_mirror_state.prepare_standard(r jsonb)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
 mid text := r->>'mirror_id'; op text := r->>'operation_id'; a jsonb := r->'authority';
 epoch text := r->>'history_epoch'; tab text := r->>'table_identity';
 m source_mirror_state.mirrors; prior source_mirror_state.fence_receipts;
 ref text; inserted boolean;
BEGIN
 IF mid IS NULL OR mid !~ '^mir_[a-f0-9]{32}$' OR op IS NULL OR op !~ '^[A-Za-z0-9_-]{1,64}$'
  OR nullif(epoch,'') IS NULL OR nullif(tab,'') IS NULL
  OR jsonb_typeof(a) IS DISTINCT FROM 'object'
  OR (SELECT count(*) FROM jsonb_object_keys(a)) <> 7
  OR EXISTS (SELECT FROM unnest(ARRAY['source_id','resource_binding_id','runtime_instance_id','capture_generation']) k
    WHERE jsonb_typeof(a->k) IS DISTINCT FROM 'string' OR nullif(a->>k,'') IS NULL)
  OR EXISTS (SELECT FROM unnest(ARRAY['owner_epoch','control_revision','credential_revision']) k
    WHERE jsonb_typeof(a->k) IS DISTINCT FROM 'number' OR a->>k !~ '^[0-9]+$')
  OR (a->>'owner_epoch')::bigint < 1 THEN
  RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT';
 END IF;
 INSERT INTO source_mirror_state.mirrors(id,source_id,table_identity,history_epoch,authority)
 VALUES(mid,a->>'source_id',tab,epoch,a) ON CONFLICT DO NOTHING;
 inserted := FOUND;
 SELECT * INTO m FROM source_mirror_state.mirrors WHERE id=mid FOR UPDATE;
 IF NOT FOUND OR m.source_id <> a->>'source_id' OR m.table_identity <> tab
  OR m.authority->'resource_binding_id' IS DISTINCT FROM a->'resource_binding_id'
  OR a->>'capture_generation' = ANY(m.excluded_capture_generations) THEN
  RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT';
 END IF;
 ref := 'sha256:' || encode(sha256(convert_to(r::text,'UTF8')), 'hex');
 SELECT * INTO prior FROM source_mirror_state.fence_receipts WHERE mirror_id=mid AND operation_id=op;
 IF FOUND THEN
  -- A completed rebuild moves the history epoch under the same fence.
  IF prior.request - 'history_epoch' <> r - 'history_epoch' OR m.authority <> a
   OR (prior.request->>'history_epoch' <> epoch AND epoch <> m.history_epoch)
   OR (prior.request->>'history_epoch' <> m.history_epoch
       AND prior.receipt_ref IS DISTINCT FROM m.gap_fence->>'receipt_ref')
   OR prior.receipt_ref <> 'sha256:' || encode(sha256(convert_to(prior.request::text,'UTF8')),'hex')
  THEN RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT'; END IF;
  RETURN prior.receipt_ref;
 END IF;
 IF NOT inserted THEN
  IF m.history_epoch <> epoch OR (a->>'owner_epoch')::bigint < (m.authority->>'owner_epoch')::bigint
   OR (a->>'control_revision')::bigint <= (m.authority->>'control_revision')::bigint
   OR (a->>'credential_revision')::bigint < (m.authority->>'credential_revision')::bigint
   OR (a->'runtime_instance_id' <> m.authority->'runtime_instance_id' AND a->'owner_epoch' = m.authority->'owner_epoch')
   OR (a->'capture_generation' <> m.authority->'capture_generation'
       AND NOT (m.authority->>'capture_generation' = ANY(m.excluded_capture_generations))) THEN
   RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT';
  END IF;
  UPDATE source_mirror_state.mirrors SET authority=a WHERE id=mid;
 END IF;
 INSERT INTO source_mirror_state.fence_receipts VALUES(mid,op,r,ref);
 RETURN ref;
END $$;

-- Identifiers are always quoted. The only unquoted SQL fragments admitted
-- below are literal built-in types or bounded numeric descriptors.
CREATE OR REPLACE FUNCTION source_mirror_state.allocate_standard(r jsonb)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
 mid text := r->>'mirror_id'; gid text := r->>'generation_id'; a jsonb := r->'authority';
 op text := r->>'operation_id'; p jsonb := r->'partition_identity'; epoch text := r->>'history_epoch';
 first_offset bigint := (r->>'start_offset')::bigint; physical text;
 m source_mirror_state.mirrors; g source_mirror_state.generations;
 col jsonb; col_name text; typ text; names text[] := '{}'; keys text[];
 defs text[] := '{}'; pk text; native jsonb := '{}'; allocation jsonb; gap jsonb;
BEGIN
 IF gid IS NULL OR gid !~ '^[a-f0-9]{32}$' OR op IS NULL OR op !~ '^[A-Za-z0-9_-]{1,64}$'
  OR nullif(r->>'schema_fingerprint','') IS NULL
  OR jsonb_typeof(r->'start_offset') IS DISTINCT FROM 'number' OR first_offset < -1
  OR p->'partition' IS DISTINCT FROM '0'::jsonb
  OR nullif(p->>'runtime_cluster_id','') IS NULL OR nullif(p->>'topic_incarnation_id','') IS NULL
  OR jsonb_typeof(r->'columns') IS DISTINCT FROM 'array'
  OR jsonb_typeof(r->'key_columns') IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT';
 END IF;
 SELECT * INTO m FROM source_mirror_state.mirrors WHERE id=mid FOR UPDATE;
 IF NOT FOUND OR m.authority IS DISTINCT FROM a OR nullif(epoch,'') IS NULL
  OR m.table_identity IS DISTINCT FROM r->>'table_identity'
  OR a->>'capture_generation' = ANY(m.excluded_capture_generations)
  OR NOT EXISTS (SELECT FROM source_mirror_state.fence_receipts f WHERE f.mirror_id=mid
   AND f.request->'authority'=a AND (f.request->>'history_epoch'=m.history_epoch OR f.receipt_ref=m.gap_fence->>'receipt_ref')) THEN
  RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT';
 END IF;
 SELECT transitions->0 INTO gap FROM source_mirror_state.history_invalidations
 WHERE table_gap AND transitions->0->>'mirror_id'=mid AND transitions->0->>'history_epoch'=epoch;
 IF FOUND AND (gap->'start_offset' IS DISTINCT FROM r->'start_offset' OR gap->'partition_identity' IS DISTINCT FROM p)
 THEN RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT'; END IF;
 FOR col IN SELECT value FROM jsonb_array_elements(r->'columns') LOOP
  col_name := col->>0; typ := col->>1;
  IF nullif(col_name,'') IS NULL OR octet_length(col_name)>63 OR col_name=ANY(names) OR typ IS NULL
   OR (typ NOT IN ('bigint','integer','smallint','boolean','text','uuid','date','bytea','jsonb','timestamp','timestamptz')
       AND typ !~ '^numeric\([1-9][0-9]{0,2},(0|[1-9][0-9]{0,2})\)$') THEN
   RAISE EXCEPTION 'MIRROR_SCHEMA_INVALID';
  END IF;
  names := array_append(names,col_name);
  defs := array_append(defs,format('%I %s',col_name,typ));
  native := native || jsonb_build_object(col_name, CASE typ WHEN 'timestamp' THEN 'timestamp without time zone'
    WHEN 'timestamptz' THEN 'timestamp with time zone' ELSE typ END);
 END LOOP;
 keys := ARRAY(SELECT jsonb_array_elements_text(r->'key_columns'));
 IF cardinality(keys)=0 OR cardinality(keys)<>(SELECT count(DISTINCT k) FROM unnest(keys) k)
  OR NOT names @> keys THEN RAISE EXCEPTION 'MIRROR_KEY_INVALID'; END IF;
 physical := 'm_' || substr(mid,5,16) || '_' || gid;
 SELECT * INTO g FROM source_mirror_state.generations WHERE id=gid OR operation_id=op FOR UPDATE;
 IF FOUND THEN
  IF g.id<>gid OR g.operation_id<>op OR g.mirror_id<>mid OR g.table_name<>physical
   OR g.capture_generation<>a->>'capture_generation' OR g.partition_identity<>p
   OR g.standard_epoch IS DISTINCT FROM epoch
   OR g.schema_fingerprint<>r->>'schema_fingerprint' OR g.column_names<>names
   OR g.status='retired' OR g.cleanup_pending OR g.write_closed OR g.anchored_profile IS NOT NULL THEN
   RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT';
  END IF;
 ELSE
  IF (m.published_generation_id IS NOT NULL AND epoch=m.history_epoch)
   OR EXISTS (SELECT FROM source_mirror_state.generations WHERE mirror_id=mid AND standard_epoch=epoch)
  THEN RAISE EXCEPTION 'MIRROR_CONTROL_CONFLICT'; END IF;
  UPDATE source_mirror_state.generations SET write_closed=true
   WHERE mirror_id=mid AND status IN ('building','catching_up','complete') AND NOT write_closed;
  INSERT INTO source_mirror_state.generations(id,mirror_id,capture_generation,operation_id,table_name,
   schema_fingerprint,key_columns,column_names,partition_identity,applied_offset,status,standard_epoch)
  VALUES(gid,mid,a->>'capture_generation',op,physical,r->>'schema_fingerprint',keys,names,p,first_offset,'building',epoch);
  SELECT string_agg(quote_ident(k),', ' ORDER BY n) INTO pk FROM unnest(keys) WITH ORDINALITY AS u(k,n);
  EXECUTE format('CREATE TABLE source_mirror.%I (%s, PRIMARY KEY (%s))',physical,array_to_string(defs,', '),pk);
  EXECUTE format('COMMENT ON TABLE source_mirror.%I IS %L',physical,
   jsonb_build_object('authority',a,'history_epoch',epoch,'start_offset',first_offset)::text);
 END IF;
 allocation := source_mirror_state.delivery_metadata(gid);
 IF allocation->'start_offset' IS DISTINCT FROM r->'start_offset'
  OR allocation->'native_types' IS DISTINCT FROM native OR allocation->'key_columns' IS DISTINCT FROM to_jsonb(keys)
  OR obj_description(format('source_mirror.%I',physical)::regclass,'pg_class')::jsonb->>'history_epoch' IS DISTINCT FROM epoch
 THEN RAISE EXCEPTION 'MIRROR_SCHEMA_INVALID'; END IF;
 RETURN gid;
END $$;

-- The Runtime supplies the drained exclusive partition end after snapshot
-- completion. Publication and its immutable receipt commit in one transaction.
CREATE OR REPLACE FUNCTION source_mirror_state.publish_standard(op text, a jsonb, gid text, end_exclusive bigint)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
 m source_mirror_state.mirrors; g source_mirror_state.generations;
 c source_mirror_state.certificates; cert jsonb; allocation jsonb;
BEGIN
 SELECT * INTO m FROM source_mirror_state.mirrors WHERE id=(
  SELECT mirror_id FROM source_mirror_state.generations WHERE id=gid) FOR UPDATE;
 SELECT * INTO g FROM source_mirror_state.generations WHERE id=gid FOR UPDATE;
 IF m.id IS NULL OR g.id IS NULL OR g.operation_id IS DISTINCT FROM op
  OR a IS DISTINCT FROM m.authority OR g.capture_generation<>a->>'capture_generation'
  OR g.capture_generation = ANY(m.excluded_capture_generations) OR g.anchored_profile IS NOT NULL
  OR g.standard_epoch IS NULL OR g.cleanup_pending OR g.write_closed OR end_exclusive IS NULL OR end_exclusive < 0 THEN
  RAISE EXCEPTION 'MIRROR_PUBLICATION_BLOCKED';
 END IF;
 allocation := source_mirror_state.delivery_metadata(gid);
 IF allocation->>'fence_receipt' IS NULL OR allocation->>'key_columns' IS NULL
  OR allocation->>'start_offset' IS NULL OR (allocation->>'start_offset')::bigint >= end_exclusive
  OR obj_description(format('source_mirror.%I',g.table_name)::regclass,'pg_class')::jsonb->>'history_epoch'
      IS DISTINCT FROM g.standard_epoch THEN
  RAISE EXCEPTION 'MIRROR_PUBLICATION_BLOCKED';
 END IF;
 SELECT * INTO c FROM source_mirror_state.certificates WHERE operation_id=op;
 IF FOUND THEN
  IF c.generation_id<>gid OR NOT c.published OR m.published_generation_id IS DISTINCT FROM gid
   OR g.status<>'published' OR c.evidence->'end_offset' IS DISTINCT FROM to_jsonb(end_exclusive-1)
   OR c.evidence->>'history_epoch' IS DISTINCT FROM m.history_epoch OR g.applied_offset<end_exclusive-1
  THEN RAISE EXCEPTION 'MIRROR_PUBLICATION_BLOCKED'; END IF;
  RETURN c.evidence;
 END IF;
 IF g.applied_offset<>end_exclusive-1 THEN RAISE EXCEPTION 'MIRROR_PUBLICATION_BLOCKED'; END IF;
 -- Serialize hand-off with all writers and History readers. The former
 -- generation remains readable through existing pins after this transaction.
 DELETE FROM source_mirror_state.live_log WHERE mirror_id=m.id AND history_epoch<>g.standard_epoch;
 UPDATE source_mirror_state.mirrors SET
   history_epoch=g.standard_epoch, commit_seq=g.staged_commit_seq, retained_commit_seq=0, retained_entry_seq=0,
   gap_fence=CASE WHEN m.history_epoch<>g.standard_epoch THEN
    jsonb_build_object('authority',a,'history_epoch',g.standard_epoch,'receipt_ref',allocation->'fence_receipt')
    ELSE gap_fence END
 WHERE id=m.id;
 cert := jsonb_build_object('operation_id',op,'generation_id',gid,'table_identity',m.table_identity,
  'capture_generation',g.capture_generation,'schema_fingerprint',g.schema_fingerprint,
  'partition_identity',g.partition_identity,'history_epoch',g.standard_epoch,
  'fence_receipt',allocation->'fence_receipt','end_offset',end_exclusive-1);
 INSERT INTO source_mirror_state.certificates(operation_id,generation_id,authority,evidence,verified_by)
 VALUES(op,gid,a,cert,'refraq-cdc-runtime');
 PERFORM source_mirror_state.publish_generation(op,a,gid,cert);
 RETURN cert;
END $$;

CREATE OR REPLACE FUNCTION source_mirror_state.observe_standard(gid text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE m source_mirror_state.mirrors; c source_mirror_state.certificates;
BEGIN
 SELECT * INTO m FROM source_mirror_state.mirrors WHERE published_generation_id=gid FOR SHARE;
 IF NOT FOUND THEN RETURN NULL; END IF;
 SELECT * INTO c FROM source_mirror_state.certificates WHERE generation_id=gid;
 IF NOT FOUND OR c.evidence->>'history_epoch' IS DISTINCT FROM m.history_epoch THEN
  RAISE EXCEPTION 'MIRROR_PUBLICATION_BLOCKED';
 END IF;
 RETURN source_mirror_state.observe_committed_publication(m.id,c.operation_id,gid,c.authority,m.history_epoch,
  m.authority,source_mirror_state.delivery_metadata(gid)->>'fence_receipt');
END $$;
