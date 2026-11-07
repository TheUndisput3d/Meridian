import meridian


def test_package_exposes_version() -> None:
    assert meridian.__version__ == "0.1.0"
