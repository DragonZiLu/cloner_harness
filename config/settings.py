"""Pabrai Cloner 超级投资者追踪系统 - 全局配置"""
import os
from pathlib import Path
from dataclasses import dataclass, field
from dotenv import load_dotenv

# 加载 .env
load_dotenv(Path(__file__).parent.parent / ".env")

PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = PROJECT_ROOT / "logs"
CRITERIA_PATH = PROJECT_ROOT / "cloner_harness" / "criteria.json"

for _dir in [DATA_DIR, LOG_DIR]:
    _dir.mkdir(parents=True, exist_ok=True)


@dataclass
class TushareConfig:
    """tushare Pro API 配置"""
    token: str = field(default_factory=lambda: os.getenv("TUSHARE_TOKEN", ""))
    requests_per_minute: int = 200
    max_retries: int = 3
    retry_delay: float = 2.0


@dataclass
class SECConfig:
    """SEC EDGAR API 配置"""
    user_agent: str = field(default_factory=lambda: os.getenv(
        "SEC_USER_AGENT", "cloner_harness/1.0 (contact@example.com)"))
    rate_limit: float = 0.1  # 10 req/s max
    base_url: str = "https://data.sec.gov"


@dataclass
class WhaleWisdomConfig:
    """WhaleWisdom API 配置"""
    api_key: str = field(default_factory=lambda: os.getenv("WHALEWISDOM_API_KEY", ""))
    base_url: str = "https://whalewisdom.com"


@dataclass
class DataromaConfig:
    """Dataroma 网站配置"""
    base_url: str = "https://www.dataroma.com"


@dataclass
class OpenFIGIConfig:
    """
    OpenFIGI API 配置
    官网: https://www.openfigi.com/api
    - 无 api_key: 每批最多 10 个 CUSIP，每分钟 25 次请求
    - 有 api_key: 每批最多 100 个 CUSIP，每分钟 250 次请求（免费注册即可获取）
    """
    api_key: str = field(default_factory=lambda: os.getenv("OPENFIGI_API_KEY", ""))
    base_url: str = "https://api.openfigi.com/v3/mapping"


# 全局配置实例
tushare_cfg = TushareConfig()
sec_cfg = SECConfig()
whalewisdom_cfg = WhaleWisdomConfig()
dataroma_cfg = DataromaConfig()
openfigi_cfg = OpenFIGIConfig()
