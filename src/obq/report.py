"""Build charts, the HTML monitor and the PDF documents from the database."""
from __future__ import annotations

import json

import jinja2
import markdown
import pandas as pd
import weasyprint

from . import charts
from . import config as cfg
from .pipeline import connect
from .study import summarise

STOCK_SQL = """
SELECT symbol, grp, avg_price, spread_ticks, spread_bps, share_at_one_tick, touch_usd, depth5_usd,
       effective_bps, realised_bps, impact_bps, c.trades, orders, share_cancelled_unfilled,
       share_cancelled_100ms, orders_per_filled_order, hidden_share, mid_share, closing_share,
       displayed, hidden, opening, closing, total
FROM m_quoted JOIN stock_group USING (symbol) JOIN m_depth USING (symbol)
JOIN m_costs c USING (symbol) JOIN m_orders USING (symbol) JOIN m_volume USING (symbol)
ORDER BY grp, spread_bps
"""

PDF_CSS = """
@page { size: A4; margin: 21mm 24mm 19mm;
        @bottom-right { content: counter(page) " / " counter(pages);
                        font: 7.5pt Lato, "Liberation Sans", sans-serif; color: #888 } }
body { font: 400 9pt/1.5 Lato, "Liberation Sans", sans-serif; color: #2b2b2b; }
h1 { font-size: 15pt; font-weight: 500; line-height: 1.25; color: #191919; margin: 0 0 9pt; }
h2 { font-size: 10pt; font-weight: 600; color: #1f4e85; margin: 14pt 0 4pt; break-after: avoid;
     padding-bottom: 2pt; border-bottom: 0.5pt solid #d5dbe3; }
strong { font-weight: 600; }
p { margin: 0 0 6pt; } ul { margin: 0 0 6pt; padding-left: 13pt; } li { margin-bottom: 2pt; }
img { width: 100%; } figure { margin: 7pt 0 9pt; break-inside: avoid; }
figcaption { font-size: 7.5pt; color: #666; }
table { border-collapse: collapse; width: 100%; font-size: 8.2pt; margin: 5pt 0 9pt; break-inside: avoid; }
th { text-align: left; font-weight: 600; border-bottom: 0.7pt solid #555; }
td { border-bottom: 0.5pt solid #e2e5ea; }
th, td { padding: 2.5pt 5pt; } td:not(:first-child), th:not(:first-child) { text-align: right; }
"""


class Numbers:
    """Looks results up by name so that no figure in the text is typed by hand."""

    def __init__(self, res: dict[str, pd.DataFrame], stocks: pd.DataFrame):
        self.res, self.stocks = res, stocks

    def row(self, name, **key):
        d = self.res[name]
        for k, v in key.items():
            d = d[d[k] == v]
        if len(d) != 1:
            raise KeyError(f"{name} {key}: {len(d)} rows")
        return d.iloc[0]

    def v(self, name, digits=2, scale=1, **key):
        x = round(self.row(name, **key)["mean"] * scale, digits)
        return f"{x:.{digits}f}".replace("-", "−")

    def pct(self, name, **key):
        return self.v(name, 0, 100, **key) + "%"

    def ci(self, name, digits=2, scale=1, **key):
        r = self.row(name, **key)
        return f"{r.lo * scale:.{digits}f} to {r.hi * scale:.{digits}f}".replace("-", "−")

    def med(self, col, digits=1, scale=1, grp=None):
        s = self.stocks if grp is None else self.stocks[self.stocks.grp == grp]
        return f"{s[col].median() * scale:.{digits}f}".replace("-", "−")

    def rng(self, col, digits=0, scale=1):
        return f"{self.stocks[col].min() * scale:.{digits}f}–{self.stocks[col].max() * scale:.{digits}f}"


def build() -> None:
    con = connect(cfg.DERIVED / "obq.duckdb")
    stocks = con.execute(STOCK_SQL).df()
    intraday = con.execute("SELECT * FROM m_intraday").df()
    res = summarise(con)
    short = dict(con.execute("""SELECT grp, 100 * avg((NOT touch_covers_order)::INT)
                                FROM passive_outcomes GROUP BY grp""").fetchall())
    con.close()

    figs = cfg.REPORTS / "figures"
    tabs = cfg.REPORTS / "results"
    figs.mkdir(parents=True, exist_ok=True)
    tabs.mkdir(exist_ok=True)
    stocks.to_csv(tabs / "stocks.csv", index=False, float_format="%.6g")
    for name, df in res.items():
        df.to_csv(tabs / f"{name}.csv", index=False, float_format="%.6g")

    charts.spreads(stocks, figs / "spreads.svg")
    charts.costs(stocks, figs / "costs.svg")
    charts.volume(stocks, figs / "volume.svg")
    charts.intraday(intraday, figs / "intraday.svg")
    charts.by_obi([(res["fill_obi"], "Filled within 60 seconds", "Share of orders, %", 100),
                   (res["saving_obi"], "Saving from waiting", "Basis points against crossing now", 1)],
                  figs / "passive_obi.svg")
    charts.by_queue([(res["fill_queue"], "Filled within 60 seconds", "Share of orders, %", 100),
                     (res["saving_queue"], "Saving from waiting", "Basis points against crossing now", 1)],
                    figs / "passive_queue.svg")

    counts = json.loads((cfg.DERIVED / "message_counts.json").read_text())
    checks = pd.read_csv(cfg.DERIVED / "book_checks.csv")
    ctx = {"n": Numbers(res, stocks), "stocks": stocks, "res": res, "date": cfg.TRADE_DATE,
           "messages": sum(counts.values()), "events": int(checks.events.sum()),
           "short": short, "placed": int(res["fill"]["n"].sum()),
           "groups": stocks.groupby("grp").symbol.apply(list).to_dict()}
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(cfg.REPORTS / "templates"),
                             undefined=jinja2.StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    env.globals["svg"] = lambda name: (figs / name).read_text().split("?>", 1)[-1]
    (cfg.REPORTS / "monitor.html").write_text(env.get_template("monitor.html.j2").render(ctx))
    text = env.get_template("research_note.md.j2").render(ctx)
    title = text.split("# ", 1)[1].split("\n", 1)[0]
    body = markdown.markdown(text, extensions=["tables"])
    html = (f"<html lang='en'><head><title>{title}</title><style>{PDF_CSS}</style></head>"
            f"<body>{body}</body></html>")
    weasyprint.HTML(string=html, base_url=str(cfg.REPORTS)).write_pdf(cfg.REPORTS / "research_note.pdf")
    print("wrote monitor.html, research_note.pdf")
