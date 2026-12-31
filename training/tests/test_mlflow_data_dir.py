"""Unit tests for ADR 0021 local data root and MLflow URI resolution."""

from __future__ import annotations

from pathlib import Path

from cerberus_training.adapters.mlflow.client import (
    resolve_cerberus_data_dir,
    resolve_tracking_uri,
)


def test_resolve_cerberus_data_dir_platforms_and_override() -> None:
    assert (
        resolve_cerberus_data_dir(
            env={"LOCALAPPDATA": r"C:\Users\dev\AppData\Local"},
            platform="win32",
            home=Path(r"C:\Users\dev"),
        )
        == Path(r"C:\Users\dev\AppData\Local\Cerberus")
    )
    assert (
        resolve_cerberus_data_dir(
            env={"CERBERUS_DATA_DIR": r"D:\cerberus-data"},
            platform="win32",
            home=Path(r"C:\Users\dev"),
        )
        == Path(r"D:\cerberus-data")
    )
    assert (
        resolve_cerberus_data_dir(
            env={},
            platform="darwin",
            home=Path("/Users/dev"),
        )
        == Path("/Users/dev/Library/Application Support/Cerberus")
    )
    assert (
        resolve_cerberus_data_dir(
            env={},
            platform="linux",
            home=Path("/home/dev"),
        )
        == Path("/home/dev/.local/share/cerberus")
    )
    assert (
        resolve_cerberus_data_dir(
            env={"XDG_DATA_HOME": "/data/xdg"},
            platform="linux",
            home=Path("/home/dev"),
        )
        == Path("/data/xdg/cerberus")
    )


def test_resolve_tracking_uri_precedence_and_lazy_mkdir(tmp_path: Path) -> None:
    assert (
        resolve_tracking_uri(
            "http://127.0.0.1:5000",
            env={"MLFLOW_TRACKING_URI": "http://env-host:5000"},
        )
        == "http://127.0.0.1:5000"
    )
    assert (
        resolve_tracking_uri(
            None,
            env={
                "MLFLOW_TRACKING_URI": "http://mlflow-host:5000",
                "GUARDIAN_MLFLOW_TRACKING_URI": "http://guardian-host:5000",
            },
        )
        == "http://mlflow-host:5000"
    )
    assert (
        resolve_tracking_uri(
            None,
            env={"GUARDIAN_MLFLOW_TRACKING_URI": "http://guardian-host:5000"},
        )
        == "http://guardian-host:5000"
    )

    data_root = tmp_path / "cerberus-data"
    uri = resolve_tracking_uri(
        None,
        env={"CERBERUS_DATA_DIR": str(data_root)},
        create_dir=False,
    )
    assert uri == f"sqlite:///{(data_root / 'mlflow' / 'mlflow.db').as_posix()}"
    assert not (data_root / "mlflow").exists()

    uri_created = resolve_tracking_uri(
        None,
        env={"CERBERUS_DATA_DIR": str(data_root)},
        create_dir=True,
    )
    assert uri_created == uri
    assert (data_root / "mlflow").is_dir()
