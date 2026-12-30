"""Generate local TLS material and immutable file-provider bundles for external Connect."""
import json
from pathlib import Path
from secrets import token_hex
import ssl
from backend.core.secrets import decrypt_secret
from backend.metadata.capture.credentials import property_value
from backend.metadata.capture.credential_protocol import PROVIDER
from backend.metadata.capture.material import install
from backend.metadata.capture.runtime_store import protected_read
from backend.metadata.sources.access import decrypt_access_blob
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12


def _java_store(directory, role, identity):
    """Generate Java PKCS12 material and protected FileConfigProvider references."""
    password_path = directory / (role + ".properties")
    if not password_path.exists():
        install(directory, password_path.name, "password=" + token_hex(24))
    password = protected_read(password_path).split(b"=", 1)[1]
    encryption = serialization.BestAvailableEncryption(password)
    ref = "${file:" + str(password_path) + ":password}"
    store = directory / (role + ".p12")
    if not store.exists():
        certs = x509.load_pem_x509_certificates(identity["ca"].encode())
        payload = pkcs12.serialize_java_truststore(
            [pkcs12.PKCS12Certificate(cert, str(i).encode()) for i, cert in enumerate(certs)], encryption
        )
        install(directory, store.name, payload)
    return str(store), ref, encryption


def engine_material(engine, directory, data):
    identities = data["identities"]
    source = identities["source"]
    ca = install(directory, "source.ca", source["ca"])
    if engine.code == "postgresql":
        return {"sslmode": "verify-full", "sslrootcert": ca}, {}
    store, password, _ = _java_store(directory, "source", source)
    identity = identities["history"]
    location, ref, encryption = _java_store(directory, "history", identity)
    security = {
        "security.protocol": "SSL",
        "ssl.endpoint.identification.algorithm": "https",
        "ssl.truststore.location": location,
        "ssl.truststore.password": ref,
    }
    if identity.get("key"):
        path = directory / "identity.p12"
        if not path.exists():
            key = serialization.load_pem_private_key(
                identity["key"].encode(),
                identity["key_password"].encode() if identity.get("key_password") else None,
            )
            chain = x509.load_pem_x509_certificates(identity["cert"].encode())
            install(
                directory,
                path.name,
                pkcs12.serialize_key_and_certificates(b"history", key, chain[0], chain[1:], encryption),
            )
        security.update(
            {"ssl.keystore.location": str(path), "ssl.keystore.password": ref, "ssl.key.password": ref}
        )
    return (
        dict(ca_file=ca, truststore=store, truststore_password=password),
        {"history": dict(bootstrap_servers=data["transport"]["bootstrap_servers"], security=security)},
    )



def system_ca():
    return Path(ssl.get_default_verify_paths().cafile).read_text()


def provider_files(directory,source,engine,site,data,transport,name):
    login=json.loads(decrypt_secret(source.capture_credential_ciphertext))
    contents="".join(k+"="+property_value(login[k])+"\n" for k in ("username","password"))
    install(directory,"login.properties",contents)
    dest=PROVIDER+"/"+name
    refs={k:"${file:"+dest+"/login.properties:"+k+"}" for k in ("username","password")}
    source_ca=data.get("identities",{}).get("source",{}).get("ca")
    if not source_ca and source.engine=="postgresql":
        source_ca=decrypt_access_blob(source.access_ciphertext).get("ssl_root_cert")
    identities=site["identities"]
    history=identities.get("history",identities.get("kafka",{}))
    if engine.code!="postgresql" and history.get("mechanism"):
        from backend.metadata.capture.runtime_store import RuntimeBlocked
        raise RuntimeBlocked("history_tls_identity_required")
    tls,schema=engine_material(engine,directory,dict(transport=transport,identities={
        "source":{"ca":source_ca or system_ca()},"history":{**history,"ca":history.get("ca") or system_ca()}}))
    return tls,schema,refs,dest


def rewrite_connect_config(config, engine, dest):
    rewritten = dict(config)
    if engine.code == "postgresql":
        rewritten["database.sslrootcert"] = dest + "/source.ca"
        return rewritten
    password = "${file:" + dest + "/source.properties:password}"
    if engine.code == "mysql":
        rewritten["database.ssl.truststore"] = dest + "/source.p12"
        rewritten["database.ssl.truststore.password"] = password
    elif engine.code == "mssql":
        rewritten["driver.trustStore"] = dest + "/source.p12"
        rewritten["driver.trustStorePassword"] = password
    else:
        rewritten["driver.javax.net.ssl.trustStore"] = dest + "/source.p12"
        rewritten["driver.javax.net.ssl.trustStorePassword"] = password
    history_password = "${file:" + dest + "/history.properties:password}"
    for role in ("producer", "consumer"):
        prefix = f"schema.history.internal.{role}."
        rewritten[prefix + "ssl.truststore.location"] = dest + "/history.p12"
        rewritten[prefix + "ssl.truststore.password"] = history_password
        if prefix + "ssl.keystore.location" in rewritten:
            rewritten[prefix + "ssl.keystore.location"] = dest + "/identity.p12"
            rewritten[prefix + "ssl.keystore.password"] = history_password
            rewritten[prefix + "ssl.key.password"] = history_password
    return rewritten
