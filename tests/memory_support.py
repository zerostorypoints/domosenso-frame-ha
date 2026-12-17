from test_controls import module


def setup_store(tmp_path):
    store = module("memory_store").Store(tmp_path, "home")
    assert store.open().state == "ready"
    records = module("memory_records")
    binding = module("memory_config").SourceBinding(
        "air", "sensor.co2", "binary_sensor.window"
    )
    ref = store.run(True, lambda db: records.resolve_source(db, binding, ("A", "B"), 0))
    return store, records, binding, ref
