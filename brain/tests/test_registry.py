from joii.body.registry import CapabilityRegistry


def test_connect_assigns_increasing_ids():
    reg = CapabilityRegistry()
    a, b = reg.connect("1.1.1.1:1"), reg.connect("2.2.2.2:2")
    assert (a.conn_id, b.conn_id) == (1, 2)
    assert len(reg) == 2


def test_component_unusable_until_hello():
    reg = CapabilityRegistry()
    c = reg.connect("p")
    assert not c.announced
    assert reg.with_cap("face") == []
    assert reg.announced() == []
    reg.hello(c.conn_id, "phone-face", "phone", ("face", "touch"))
    assert c.announced and c.body == "phone" and c.src == "phone-face"
    assert reg.with_cap("face") == [c]
    assert reg.with_cap("vibrate") == []


def test_multiple_clients_filtered_by_cap():
    reg = CapabilityRegistry()
    phone, desk, quiet = reg.connect("phone"), reg.connect("desk"), reg.connect("quiet")
    reg.hello(phone.conn_id, "phone-face", "phone", ("face", "touch", "vibrate", "battery"))
    reg.hello(desk.conn_id, "phone-face", "phone", ("face", "touch"))
    assert reg.with_cap("face") == [phone, desk]
    assert reg.with_cap("vibrate") == [phone]
    assert reg.announced() == [phone, desk]
    assert reg.all() == [phone, desk, quiet]


def test_repeated_hello_replaces_caps():
    reg = CapabilityRegistry()
    c = reg.connect("p")
    reg.hello(c.conn_id, "phone-face", "phone", ("face", "battery"))
    reg.hello(c.conn_id, "phone-face", "phone", ("face",))
    assert reg.with_cap("battery") == []


def test_disconnect_forgets():
    reg = CapabilityRegistry()
    c = reg.connect("p")
    reg.hello(c.conn_id, "phone-face", "phone", ("face",))
    assert reg.disconnect(c.conn_id) is c
    assert reg.get(c.conn_id) is None
    assert reg.with_cap("face") == []
    assert len(reg) == 0
    assert reg.disconnect(c.conn_id) is None  # idempotent


def test_ids_not_reused_after_disconnect():
    reg = CapabilityRegistry()
    a = reg.connect("p")
    reg.disconnect(a.conn_id)
    assert reg.connect("p").conn_id == 2
