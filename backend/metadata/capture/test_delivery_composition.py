"""Standard delivery binds snapshot publication to StandardTarget."""

from types import SimpleNamespace

from backend.metadata.capture.delivery_composition import SourceDelivery, target_authority
from backend.metadata.mirrors.standard_target import StandardTarget


def test_target_authority_maps_binding_id():
    state = dict(source_id="src", binding_id="cap", owner_epoch=1, runtime_instance_id="runtime",
                 control_revision=2, credential_revision=3, capture_generation=4)
    assert target_authority(state)["resource_binding_id"] == "cap"
    assert target_authority(state)["capture_generation"] == "4"


def test_delivery_holds_standard_target():
    delivery = SourceDelivery(source_id="src", profile=SimpleNamespace(scope={}, engine_code="postgresql", snapshot={}),
                              streams=SimpleNamespace(close=lambda: None), target=StandardTarget(engine=None),
                              application=SimpleNamespace(), source=SimpleNamespace(id="src"))
    assert isinstance(delivery.target, StandardTarget)
    delivery.close()
