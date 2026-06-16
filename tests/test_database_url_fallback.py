"""Test DATABASE_URL fallback logic in api/main.py.

Acceptance criteria:
1. DATABASE_URL resolves from .env file when process env is unset
2. Process env overrides when set
"""

import os
import sys
import tempfile
from pathlib import Path

# Ensure we import from the cryptotrader repo, not the workspace
sys.path.insert(0, "/home/flip/cryptotrader")

# Clear cached modules for fresh state
for mod in list(sys.modules.keys()):
    if mod.startswith("api."):
        del sys.modules[mod]

from api.main import _get_database_url, _load_runtime_env, _runtime_env_path


def test_env_file_path():
    """Verify the .env file path resolves correctly."""
    path = _runtime_env_path()
    print(f"Runtime env path: {path}")
    # .env may or may not exist; the path is correct either way
    exists = path.exists()
    print(f"  -> {path} exists: {exists}")
    assert path.is_absolute(), "Path should be absolute"
    assert str(path).endswith(".env"), "Path should end with .env"


def test_load_runtime_env_returns_dict():
    """_load_runtime_env returns a dict of string values."""
    result = _load_runtime_env()
    assert isinstance(result, dict), f"Expected dict, got {type(result)}"
    for k, v in result.items():
        assert isinstance(k, str) and isinstance(v, str), f"Key/val should be str: {k}={v}"
    print(f"  -> _load_runtime_env() returned {len(result)} keys: OK")


def test_process_env_overrides():
    """Process env DATABASE_URL takes priority over .env file."""
    old_val = os.environ.pop("DATABASE_URL", None)
    try:
        os.environ["DATABASE_URL"] = "postgresql://process-env/cryptotrader"
        result = _get_database_url()
        assert result == "postgresql://process-env/cryptotrader", \
            f"Expected process env override, got {result}"
        print(f"  -> Process env override: {result} OK")
    finally:
        if old_val is not None:
            os.environ["DATABASE_URL"] = old_val
        else:
            os.environ.pop("DATABASE_URL", None)


def test_env_file_fallback():
    """When process env is unset, falls back to .env file values."""
    old_val = os.environ.pop("DATABASE_URL", None)
    try:
        # Create a temp .env file with a known DATABASE_URL
        env_path = _runtime_env_path()
        backup = None
        if env_path.exists():
            backup = env_path.read_text()
        
        # Write a test .env file
        env_path.write_text("DATABASE_URL=postgresql://env-file/cryptotrader\n")
        
        # Clear process env and check fallback
        os.environ.pop("DATABASE_URL", None)
        result = _get_database_url()
        print(f"  -> Fallback result: {result}")
        assert result == "postgresql://env-file/cryptotrader", \
            f"Expected env file fallback, got {result}"
        print(f"  -> Env file fallback: OK")
        
        # Restore backup
        if backup is not None:
            env_path.write_text(backup)
        elif env_path.exists():
            env_path.unlink()
    finally:
        if old_val is not None:
            os.environ["DATABASE_URL"] = old_val


def test_runtime_env_path_custom():
    """CRYPTOTRADER_ENV_FILE env var overrides default path."""
    old_cryptotrader = os.environ.pop("CRYPTOTRADER_ENV_FILE", None)
    old_db = os.environ.pop("DATABASE_URL", None)
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".env", delete=False) as f:
            f.write("DATABASE_URL=postgresql://custom/cryptotrader\n")
            custom_path = f.name
        
        os.environ["CRYPTOTRADER_ENV_FILE"] = custom_path
        os.environ.pop("DATABASE_URL", None)  # clear process env
        
        # Reload to pick up new path
        for mod in list(sys.modules.keys()):
            if mod.startswith("api."):
                del sys.modules[mod]
        from api.main import _get_database_url
        
        result = _get_database_url()
        print(f"  -> Custom path result: {result}")
        assert result == "postgresql://custom/cryptotrader", \
            f"Expected custom path fallback, got {result}"
        print(f"  -> Custom CRYPTOTRADER_ENV_FILE: OK")
    finally:
        if old_cryptotrader is not None:
            os.environ["CRYPTOTRADER_ENV_FILE"] = old_cryptotrader
        else:
            os.environ.pop("CRYPTOTRADER_ENV_FILE", None)
        if old_db is not None:
            os.environ["DATABASE_URL"] = old_db
        os.unlink(custom_path)


if __name__ == "__main__":
    print("=== DATABASE_URL Fallback Tests ===\n")
    
    print("1. Env file path resolved:")
    test_env_file_path()
    
    print("\n2. Load runtime env returns dict:")
    test_load_runtime_env_returns_dict()
    
    print("\n3. Process env overrides:")
    test_process_env_overrides()
    
    print("\n4. Env file fallback:")
    test_env_file_fallback()
    
    print("\n5. Custom CRYPTOTRADER_ENV_FILE:")
    test_runtime_env_path_custom()
    
    print("\n=== All tests passed ===")
