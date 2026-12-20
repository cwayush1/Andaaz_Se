import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
# Use the ordinary HTTPS downloader on campus networks and behind proxies.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
MAX_BYTES = 2 * 1024**3
MAX_SECONDS = 15 * 60


@dataclass(frozen=True)
class Settings:
    data: Path = Path(os.getenv("DATA_DIR", ROOT / "var")).resolve()
    engine: str = os.getenv("ENGINE", "cpu")
    whisper: str = os.getenv("WHISPER_MODEL", "base")
    secure: bool = os.getenv("SECURE_COOKIE") == "1"
    password: str = os.getenv("ACCESS_PASSWORD", "")
    region: str = os.getenv("AWS_REGION", "us-east-1")
    bucket: str = os.getenv("TRANSCRIBE_BUCKET", "")
    model: str = os.getenv("BEDROCK_MODEL_ID", "")
    days: int = int(os.getenv("RETENTION_DAYS", "30"))
    gpu_python: str = os.getenv("GPU_PYTHON", "")
    ocr: bool = os.getenv("GPU_OCR") == "1"
    host: str = os.getenv("PUBLIC_HOST", "")
    public_access: bool = os.getenv("PUBLIC_ACCESS") == "1"

    def __post_init__(self):
        if self.engine not in {"cpu", "gpu", "aws"}:
            raise ValueError("ENGINE must be cpu, gpu or aws.")
        if not 1 <= self.days <= 365:
            raise ValueError("Choose 1 to 365 days for retention.")
        if self.engine == "aws" and not (self.bucket and self.model):
            raise ValueError("Set TRANSCRIBE_BUCKET and BEDROCK_MODEL_ID.")
        if self.host and not self.secure:
            raise ValueError("PUBLIC_HOST requires SECURE_COOKIE=1.")
        if self.public_access:
            if not self.host or self.password:
                raise ValueError(
                    "PUBLIC_ACCESS=1 requires PUBLIC_HOST and an empty ACCESS_PASSWORD."
                )
        elif (self.host or self.engine == "aws") and not self.password:
            raise ValueError(
                "Set ACCESS_PASSWORD or explicitly enable PUBLIC_ACCESS=1 for HTTPS."
            )
