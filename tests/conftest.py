def pytest_configure(config):
    config.addinivalue_line(
        "markers", "link: needs the Ableton Link Python module (skipped otherwise)"
    )
