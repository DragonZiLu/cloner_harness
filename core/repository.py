"""
core/repository.py — SQLite 持久化层
====================================
替代原来的 CSV 文件，提供结构化查询能力。

表结构:
  holdings     — 周度持仓快照 (investor, symbol, week)
  scores       — 周度评分记录 (symbol, week, d1-d5)
  signals      — 周度信号变化 (week, change_type)
  investors    — 投资者元数据
  stock_info   — 股票基础信息

设计原则:
  - 所有写入操作幂等（同一 week 重复运行不产生重复数据）
  - 支持跨周查询（信号变化检测的基础）
  - 单文件 SQLite，不需要额外配置
"""

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Any, Generator

from core.models import Holding, StockScore, SignalChange, Investor

logger = logging.getLogger(__name__)

# 默认数据库路径
DEFAULT_DB_PATH = Path(__file__).parent.parent / "data" / "cloner.db"


class Repository:
    """SQLite 数据仓库"""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        """获取数据库连接（自动提交/关闭）"""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self):
        """初始化数据库表结构"""
        with self._conn() as conn:
            conn.executescript("""
            -- 投资者表
            CREATE TABLE IF NOT EXISTS investors (
                name TEXT PRIMARY KEY,
                fund_name TEXT NOT NULL DEFAULT '',
                cik TEXT DEFAULT '',
                market TEXT DEFAULT 'US',
                style TEXT DEFAULT '',
                weight REAL DEFAULT 0.5,
                note TEXT DEFAULT '',
                source_priority TEXT DEFAULT '[]'
            );

            -- 股票信息表
            CREATE TABLE IF NOT EXISTS stock_info (
                symbol TEXT PRIMARY KEY,
                name TEXT DEFAULT '',
                market TEXT DEFAULT 'US',
                cusip TEXT DEFAULT '',
                sector TEXT DEFAULT '',
                currency TEXT DEFAULT 'USD'
            );

            -- 周度持仓快照
            CREATE TABLE IF NOT EXISTS holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                week TEXT NOT NULL,
                investor TEXT NOT NULL,
                symbol TEXT NOT NULL,
                stock_name TEXT DEFAULT '',
                market TEXT DEFAULT 'US',
                cusip TEXT DEFAULT '',
                shares INTEGER DEFAULT 0,
                value_usd INTEGER DEFAULT 0,
                portfolio_pct REAL DEFAULT 0.0,
                change_type TEXT DEFAULT 'hold',
                change_pct REAL DEFAULT 0.0,
                filing_date TEXT DEFAULT '',
                quarter_end TEXT DEFAULT '',
                source TEXT DEFAULT '',
                confidence TEXT DEFAULT 'medium',
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(week, investor, symbol, source)
            );
            CREATE INDEX IF NOT EXISTS idx_holdings_week ON holdings(week);
            CREATE INDEX IF NOT EXISTS idx_holdings_symbol ON holdings(symbol);
            CREATE INDEX IF NOT EXISTS idx_holdings_investor ON holdings(investor);

            -- 周度评分记录
            CREATE TABLE IF NOT EXISTS scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                week TEXT NOT NULL,
                symbol TEXT NOT NULL,
                name TEXT DEFAULT '',
                market TEXT DEFAULT 'US',
                d1_consensus INTEGER DEFAULT 0,
                d2_position_change INTEGER DEFAULT 0,
                d3_concentration INTEGER DEFAULT 0,
                d4_time_decay INTEGER DEFAULT 0,
                d5_valuation INTEGER DEFAULT 0,
                total_score INTEGER DEFAULT 0,
                signal TEXT DEFAULT '',
                confidence TEXT DEFAULT 'medium',
                holder_count INTEGER DEFAULT 0,
                holders TEXT DEFAULT '[]',
                new_buyers TEXT DEFAULT '[]',
                increasers TEXT DEFAULT '[]',
                source TEXT DEFAULT '',
                r1 TEXT DEFAULT '',
                r2 TEXT DEFAULT '',
                r3 TEXT DEFAULT '',
                r4 TEXT DEFAULT '',
                r5 TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(week, symbol)
            );
            CREATE INDEX IF NOT EXISTS idx_scores_week ON scores(week);
            CREATE INDEX IF NOT EXISTS idx_scores_signal ON scores(week, signal);

            -- 周度信号变化
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                week TEXT NOT NULL,
                prev_week TEXT DEFAULT '',
                change_type TEXT NOT NULL,
                symbol TEXT NOT NULL,
                name TEXT DEFAULT '',
                data JSON DEFAULT '{}',
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_signals_week ON signals(week);
            """)

    # ── 投资者 ──────────────────────────────

    def upsert_investor(self, investor: Investor):
        """插入或更新投资者"""
        with self._conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO investors
                    (name, fund_name, cik, market, style, weight, note, source_priority)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                investor.name, investor.fund_name, investor.cik,
                investor.market, investor.style, investor.weight,
                investor.note, json.dumps(investor.source_priority),
            ))

    def upsert_investors(self, investors: List[Investor]):
        """批量 upsert"""
        with self._conn() as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO investors
                    (name, fund_name, cik, market, style, weight, note, source_priority)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, [
                (i.name, i.fund_name, i.cik, i.market, i.style, i.weight,
                 i.note, json.dumps(i.source_priority))
                for i in investors
            ])

    def get_investors(self, market: Optional[str] = None) -> List[Dict]:
        """获取投资者列表"""
        with self._conn() as conn:
            if market:
                rows = conn.execute(
                    "SELECT * FROM investors WHERE market=? ORDER BY weight DESC", (market,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM investors ORDER BY market, weight DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    # ── 持仓 ────────────────────────────────

    def save_holdings(self, week: str, holdings_by_investor: Dict[str, List], source: str = ""):
        """
        保存周度持仓快照

        Args:
            week: ISO 周号 "2026-W22"
            holdings_by_investor: {investor_name: [Holding dict, ...]}
            source: 数据来源标识
        """
        with self._conn() as conn:
            # 先删本周旧数据（幂等）
            conn.execute("DELETE FROM holdings WHERE week=?", (week,))

            rows = []
            for investor, holdings in holdings_by_investor.items():
                for h in holdings:
                    if isinstance(h, Holding):
                        h = h.to_dict()
                    rows.append((
                        week, investor,
                        h.get("stock_symbol", h.get("investor", "")),
                        h.get("stock_name", ""),
                        h.get("market", "US"),
                        h.get("cusip", ""),
                        h.get("shares", 0),
                        h.get("value_usd", 0),
                        h.get("portfolio_pct", 0.0),
                        h.get("change_type", "hold"),
                        h.get("change_pct", 0.0),
                        h.get("filing_date", ""),
                        h.get("quarter_end", ""),
                        source or h.get("source", ""),
                        h.get("confidence", "medium"),
                    ))

            if rows:
                conn.executemany("""
                    INSERT INTO holdings
                        (week, investor, symbol, stock_name, market, cusip,
                         shares, value_usd, portfolio_pct, change_type, change_pct,
                         filing_date, quarter_end, source, confidence)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, rows)
                logger.info(f"[Repository] 保存 {len(rows)} 条持仓 → holdings (week={week})")

    def get_holdings(self, week: str, investor: Optional[str] = None) -> List[Dict]:
        """获取指定周的持仓"""
        with self._conn() as conn:
            if investor:
                rows = conn.execute(
                    "SELECT * FROM holdings WHERE week=? AND investor=?",
                    (week, investor)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM holdings WHERE week=?", (week,)
                ).fetchall()
            return [dict(r) for r in rows]

    def get_holdings_by_investor(self, week: str) -> Dict[str, List[Dict]]:
        """获取指定周的全部持仓（按投资者分组）"""
        result = {}
        holdings = self.get_holdings(week)
        for h in holdings:
            inv = h["investor"]
            result.setdefault(inv, []).append(h)
        return result

    # ── 评分 ────────────────────────────────

    def save_scores(self, week: str, scores: Dict[str, Dict]):
        """
        保存周度评分

        Args:
            week: ISO 周号
            scores: {symbol: StockScore dict}
        """
        with self._conn() as conn:
            conn.execute("DELETE FROM scores WHERE week=?", (week,))

            rows = []
            for symbol, s in scores.items():
                if isinstance(s, StockScore):
                    s = s.to_dict()
                rows.append((
                    week, symbol,
                    s.get("name", ""), s.get("market", ""),
                    s.get("d1_consensus", 0), s.get("d2_position_change", 0),
                    s.get("d3_concentration", 0), s.get("d4_time_decay", 0),
                    s.get("d5_valuation", 0), s.get("total_score", 0),
                    s.get("signal", ""), s.get("confidence", "medium"),
                    s.get("holder_count", 0),
                    json.dumps(s.get("holders", []), ensure_ascii=False),
                    json.dumps(s.get("new_buyers", []), ensure_ascii=False),
                    json.dumps(s.get("increasers", []), ensure_ascii=False),
                    s.get("source", ""),
                    s.get("r1", ""), s.get("r2", ""), s.get("r3", ""),
                    s.get("r4", ""), s.get("r5", ""),
                ))

            if rows:
                conn.executemany("""
                    INSERT INTO scores
                        (week, symbol, name, market,
                         d1_consensus, d2_position_change, d3_concentration,
                         d4_time_decay, d5_valuation, total_score,
                         signal, confidence, holder_count, holders, new_buyers, increasers,
                         source, r1, r2, r3, r4, r5)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, rows)
                logger.info(f"[Repository] 保存 {len(rows)} 条评分 → scores (week={week})")

    def get_scores(self, week: str, signal: Optional[str] = None) -> List[Dict]:
        """获取指定周的评分"""
        with self._conn() as conn:
            if signal:
                rows = conn.execute(
                    "SELECT * FROM scores WHERE week=? AND signal=? ORDER BY total_score DESC",
                    (week, signal)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM scores WHERE week=? ORDER BY total_score DESC", (week,)
                ).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                # 反序列化 JSON 字段
                for field in ("holders", "new_buyers", "increasers"):
                    try:
                        d[field] = json.loads(d.get(field, "[]"))
                    except (json.JSONDecodeError, TypeError):
                        d[field] = []
                results.append(d)
            return results

    def get_previous_weeks(self, current_week: str, n: int = 5) -> List[str]:
        """获取前 n 周的列表"""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT DISTINCT week FROM scores
                WHERE week < ?
                ORDER BY week DESC LIMIT ?
            """, (current_week, n)).fetchall()
            return [r[0] for r in rows]

    def get_score_history(self, symbol: str, limit: int = 10) -> List[Dict]:
        """获取某只股票的历史评分"""
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT week, total_score, signal, d1_consensus, d2_position_change,
                       d3_concentration, d4_time_decay, d5_valuation
                FROM scores WHERE symbol=? ORDER BY week DESC LIMIT ?
            """, (symbol, limit)).fetchall()
            return [dict(r) for r in rows]

    # ── 信号变化 ──────────────────────────────

    def save_signals(self, week: str, signals: SignalChange):
        """保存信号变化"""
        with self._conn() as conn:
            conn.execute("DELETE FROM signals WHERE week=?", (week,))

            rows = []
            for change_type, items in [
                ("new_strong_clone", signals.new_strong_clone),
                ("signal_upgrade", signals.signal_upgrade),
                ("signal_downgrade", signals.signal_downgrade),
                ("score_change_major", signals.score_change_major),
                ("multi_investor_increase", signals.multi_investor_increase),
                ("exit", signals.exits),
            ]:
                for item in items:
                    rows.append((
                        week, signals.prev_week, change_type,
                        item.get("symbol", ""),
                        item.get("name", ""),
                        json.dumps(item, ensure_ascii=False),
                    ))

            if rows:
                conn.executemany("""
                    INSERT INTO signals (week, prev_week, change_type, symbol, name, data)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, rows)
                logger.info(f"[Repository] 保存 {len(rows)} 条信号变化 → signals (week={week})")

    def get_signals(self, week: str) -> List[Dict]:
        """获取指定周的信号变化"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM signals WHERE week=?", (week,)
            ).fetchall()
            results = []
            for r in rows:
                d = dict(r)
                try:
                    d["data"] = json.loads(d.get("data", "{}"))
                except (json.JSONDecodeError, TypeError):
                    d["data"] = {}
                results.append(d)
            return results

    # ── 股票信息 ──────────────────────────────

    def upsert_stock_info(self, symbol: str, name: str = "", market: str = "US",
                          cusip: str = "", sector: str = "", currency: str = "USD"):
        """更新股票信息"""
        with self._conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO stock_info (symbol, name, market, cusip, sector, currency)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (symbol, name, market, cusip, sector, currency))

    def get_stock_info(self, symbol: str) -> Optional[Dict]:
        """获取股票信息"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM stock_info WHERE symbol=?", (symbol,)
            ).fetchone()
            return dict(row) if row else None

    # ── 统计查询 ──────────────────────────────

    def get_week_summary(self, week: str) -> Dict:
        """获取指定周的汇总统计"""
        with self._conn() as conn:
            total_investors = conn.execute(
                "SELECT COUNT(DISTINCT investor) FROM holdings WHERE week=?", (week,)
            ).fetchone()[0]

            total_stocks = conn.execute(
                "SELECT COUNT(*) FROM scores WHERE week=?", (week,)
            ).fetchone()[0]

            consensus = conn.execute("""
                SELECT COUNT(*) FROM scores WHERE week=? AND holder_count >= 3
            """, (week,)).fetchone()[0]

            signal_counts = {}
            for row in conn.execute("""
                SELECT signal, COUNT(*) as cnt FROM scores
                WHERE week=? GROUP BY signal
            """, (week,)).fetchall():
                signal_counts[row[0]] = row[1]

            return {
                "total_investors": total_investors,
                "total_stocks": total_stocks,
                "consensus_stocks": consensus,
                "signal_counts": signal_counts,
            }

    def close(self):
        """关闭（SQLite 无需显式关闭连接，保留用于接口一致性）"""
        pass
