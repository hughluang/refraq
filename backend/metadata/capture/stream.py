"""Bounded reads of single-partition, uncompacted Debezium streams."""

from dataclasses import asdict, replace
import json
import logging

from confluent_kafka import Consumer, IsolationLevel, KafkaError, KafkaException, TopicCollection, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec, ConfigResource, ResourceType

from backend.metadata.capture.engines import CONNECTOR_VERSION
from backend.metadata.capture.runtime_store import RuntimeBlocked
from backend.metadata.mirrors.types import PartitionIdentity, Record


def unpack(raw):
    data=json.loads(raw)
    return data["payload"] if isinstance(data,dict) and "schema" in data and "payload" in data else data


class Streams:
    def __init__(self, config, group, cluster_id):
        options={**config,"log_level":0,"logger":logging.Logger("cdc",level=100),"allow.auto.create.topics":False}
        self.admin=AdminClient(options)
        self.cluster=cluster_id
        if self.admin.describe_cluster(request_timeout=5).result(6).cluster_id!=cluster_id:
            raise RuntimeBlocked("cluster_mismatch")
        self.consumer=Consumer({**options,"group.id":group,"enable.auto.commit":False,
            "auto.offset.reset":"error","isolation.level":"read_committed","enable.auto.offset.store":False})

    def close(self):
        self.consumer.close()

    def identity(self, topic, *, create=False):
        try:
            desc=self.admin.describe_topics(TopicCollection([topic]),request_timeout=5)[topic].result(6)
        except KafkaException as error:
            if not create or error.args[0].code()!=KafkaError.UNKNOWN_TOPIC_OR_PART:
                raise
            new=NewTopic(topic,num_partitions=1,replication_factor=-1,config={"cleanup.policy":"delete"})
            try:
                self.admin.create_topics([new],request_timeout=5)[topic].result(6)
            except KafkaException as conflict:
                if conflict.args[0].code()!=KafkaError.TOPIC_ALREADY_EXISTS:
                    raise
            return self.identity(topic)
        if len(desc.partitions)!=1 or not desc.topic_id or str(desc.topic_id)=="AAAAAAAAAAAAAAAAAAAAAA":
            raise RuntimeBlocked("invalid_capture_topic")
        resource=ConfigResource(ResourceType.TOPIC,topic)
        config=self.admin.describe_configs([resource],request_timeout=5)[resource].result(6)
        if config["cleanup.policy"].value!="delete":
            raise RuntimeBlocked("compacted_capture_topic")
        return asdict(PartitionIdentity(self.cluster,str(desc.topic_id),0))

    def bounds(self,topic,identity,*,stopped=False):
        if identity!=self.identity(topic):
            raise RuntimeBlocked("delivery_partition_identity_mismatch")
        part=TopicPartition(topic,0)
        def offset(spec,isolation):
            return self.admin.list_offsets({part:spec},isolation_level=isolation,request_timeout=5)[part].result(6).offset
        low=offset(OffsetSpec.earliest(),IsolationLevel.READ_COMMITTED)
        end=offset(OffsetSpec.latest(),IsolationLevel.READ_COMMITTED)
        if low<0 or end<low or (stopped and end!=offset(OffsetSpec.latest(),IsolationLevel.READ_UNCOMMITTED)):
            raise RuntimeBlocked("delivery_boundary_unconfirmed")
        return low,end

    def messages(self,topic,identity,cursor,*,boundary=None):
        low,end=self.bounds(topic,identity)
        if not low<=cursor<=end or (boundary is not None and end!=boundary):
            raise RuntimeBlocked("delivery_continuity_lost")
        if cursor==end:
            return []
        self.consumer.assign([TopicPartition(topic,0,cursor)])
        messages=self.consumer.consume(min(250,end-cursor),timeout=1)
        for offset,msg in enumerate(messages,cursor):
            if msg.error() or msg.offset()!=offset or msg.topic()!=topic or msg.partition()!=0:
                raise RuntimeBlocked("delivery_continuity_lost")
        if self.identity(topic)!=identity:
            raise RuntimeBlocked("delivery_partition_identity_mismatch")
        return messages


def decode_batch(messages,engine,profile,entry,manifest,lineage):
    """Bind event schemas to authoritative source metadata before applying any row."""
    name=entry["qualified_table"]
    schema,table=name.split(".")
    result=[]
    for msg in messages:
        key,value=msg.key(),msg.value()
        if value is None:
            result.append(Record(msg.offset(),entry["table_identity"],lineage,"tombstone","live",{},None))
            continue
        decoder=engine.decoder(table_identity=entry["table_identity"],capture_generation=lineage,
            database=profile.scope["database"],namespace=profile.scope["topic_prefix"],schema_name=schema,
            table_name=table,connector_version=CONNECTOR_VERSION,key_schema=json.loads(key)["schema"],
            value_schema=json.loads(value)["schema"])
        if set(decoder.columns)!=set(manifest["columns"]) or set(decoder.key_fields)!=set(manifest["key_columns"]):
            raise RuntimeBlocked("source_schema_changed")
        record=decoder.decode(offset=msg.offset(),key=key,value=value)
        result.append(replace(record,payload_bytes=len(key)+len(value)+sum(len(k.encode())+len(v or b"") for k,v in msg.headers() or [])))
    return result
