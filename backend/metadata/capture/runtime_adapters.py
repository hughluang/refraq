"""Bounded private TLS adapters; Connect is lifecycle-only."""

import json
import ssl
from urllib.parse import urlsplit

import httpx


from backend.metadata.capture.faults import ConnectFault, classify_connect_reply
from backend.metadata.capture.profile_support import CONNECTOR_NAME
from backend.metadata.capture.runtime_store import RuntimeBlocked, protected_read


MAX_TRANSPORT_TIMEOUT_SECONDS = 120
MAX_TRANSPORT_RESPONSE_BYTES = 1048576


def private_tls_context(ca_file, cert_file, key_file):
    protected_read(ca_file)
    protected_read(cert_file)
    protected_read(key_file)
    context = ssl.create_default_context(cafile=str(ca_file))
    context.load_cert_chain(str(cert_file), str(key_file))
    return context


class PrivateHTTP:
    def __init__(self, *, origin, ca_file, cert_file, key_file, timeout_seconds,
                 max_response_bytes, transport=None):
        url = urlsplit(origin)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.path not in {"", "/"} or url.query or url.fragment):
            raise RuntimeBlocked("private_https_origin_required")
        if (not 0 < timeout_seconds <= MAX_TRANSPORT_TIMEOUT_SECONDS
                or not 0 < max_response_bytes <= MAX_TRANSPORT_RESPONSE_BYTES):
            raise RuntimeBlocked("invalid_transport_bounds")
        context = private_tls_context(ca_file, cert_file, key_file)
        self.client = httpx.Client(
            base_url=origin.rstrip("/"), verify=context, timeout=timeout_seconds,
            follow_redirects=False, trust_env=False, transport=transport,
        )
        self.limit = max_response_bytes

    def request(self, method, path, payload=None, *, missing=False):
        try:
            with self.client.stream(method, path, json=payload) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > self.limit:
                        raise RuntimeBlocked("response_bound_exceeded")
                if missing and response.status_code == 404:
                    return None
                if response.status_code not in {200, 201, 202, 204}:
                    raise classify_connect_reply(response.status_code, bytes(body))
                result = json.loads(body) if body else None
                if missing and result is None:
                    raise RuntimeBlocked("private_http_unconfirmed")
                return result
        except ConnectFault:
            raise
        except RuntimeBlocked:
            raise
        except httpx.TimeoutException:
            raise RuntimeBlocked("private_http_uncertain") from None
        except httpx.ConnectError:
            raise ConnectFault("connect_unreachable") from None
        except (httpx.HTTPError, ValueError):
            raise RuntimeBlocked("private_http_uncertain") from None

    def close(self):
        self.client.close()


class ConnectLifecycle:
    def __init__(self, http, connector_name):
        if CONNECTOR_NAME.fullmatch(connector_name) is None:
            raise RuntimeBlocked("connector_not_allowlisted")
        self.http = http
        self.name = connector_name
        self.path = "/connectors/" + connector_name

    def stop(self):
        # Stop preserves offsets and the connector. It is never delete/pause.
        self.http.request("PUT", self.path + "/stop")

    def configure(self, config):
        self.http.request("PUT", self.path + "/config", config)

    def configuration(self):
        observed = self.http.request("GET", self.path + "/config", missing=True)
        if observed is not None and not isinstance(observed, dict):
            raise RuntimeBlocked("configuration_outcome_uncertain")
        return observed

    def configured(self, config):
        observed = self.configuration()
        return observed == config or observed == {**config, "name": self.name}

    def resume(self):
        self.http.request("PUT", self.path + "/resume")

    def running(self):
        status = self.http.request("GET", self.path + "/status")
        if (not isinstance(status, dict) or not isinstance(status.get("connector"), dict)
                or not isinstance(status.get("tasks"), list)
                or not all(isinstance(task, dict) for task in status["tasks"])):
            raise RuntimeBlocked("configuration_outcome_uncertain")
        states = [status["connector"].get("state"), *(task.get("state") for task in status["tasks"])]
        if "FAILED" in states:
            raise RuntimeBlocked("connector_failed")
        return len(states) > 1 and all(state == "RUNNING" for state in states)

    def stopped(self):
        status = self.http.request("GET", self.path + "/status")
        return (
            isinstance(status, dict)
            and isinstance(status.get("connector"), dict)
            and status["connector"].get("state") == "STOPPED"
            and isinstance(status.get("tasks"), list)
            and all(isinstance(task, dict) and task.get("state") == "STOPPED"
                    for task in status["tasks"])
        )



    def exists(self):
        return self.http.request("GET",self.path+"/status",missing=True) is not None

    def offsets(self):
        data=self.http.request("GET",self.path+"/offsets")
        rows=data.get("offsets") if isinstance(data,dict) else None
        if not rows or not all(r.get("partition") and r.get("offset") for r in rows):
            raise RuntimeBlocked("capture_offset_unconfirmed")
        return rows
