"""Draw docs/architecture.png (python docs/make_architecture.py)."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

INK, MUTED, LINE = "#1f2933", "#52606d", "#9aa5b1"
FILL = {"data": "#e6f0fa", "index": "#e8f5e9", "route": "#fff4e0", "check": "#fdecea", "api": "#ede7f6"}

fig, ax = plt.subplots(figsize=(14, 7.6), dpi=200)
ax.set_xlim(0, 140)
ax.set_ylim(-5, 76)
ax.axis("off")


def box(x, y, w, h, title, lines, kind):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.4,rounding_size=1.2",
                                facecolor=FILL[kind], edgecolor=LINE, linewidth=1))
    ax.text(x + w / 2, y + h - 2.6, title, ha="center", va="top", fontsize=10.5, color=INK, weight="bold")
    ax.text(x + w / 2, y + h - 6.4, "\n".join(lines), ha="center", va="top", fontsize=8.2, color=MUTED,
            linespacing=1.35)
    return (x, y, w, h)


def arrow(a, b, label=None, from_side="r", to_side="l"):
    def point(bx, side):
        x, y, w, h = bx
        return {"r": (x + w, y + h / 2), "l": (x, y + h / 2), "t": (x + w / 2, y + h), "b": (x + w / 2, y)}[side]
    p, q = point(a, from_side), point(b, to_side)
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=12, color=LINE, linewidth=1.2,
                                 connectionstyle="arc3,rad=0"))
    if label:
        ax.text((p[0] + q[0]) / 2, (p[1] + q[1]) / 2 + 1.2, label, ha="center", fontsize=7.5, color=MUTED)


ax.text(2, 73, "Local Database QA: how a question is answered (everything runs on one machine)",
        fontsize=13, color=INK, weight="bold")

docs = box(2, 40, 20, 26, "documents/", ["CSV, XLSX, SQLite", "PDF, DOCX, TXT, MD", "answered tickets"], "data")
ingest = box(28, 40, 22, 26, "Ingest", ["python -m src.ingest", "header, key, type detection", "record card per row",
                                        "chunks for prose", "skips unchanged files"], "data")
recdb = box(56, 54, 24, 14, "Records DB (SQLite)", ["one table per sheet/CSV", "catalog: types, samples, keys"], "index")
hyb = box(56, 37.5, 24, 14, "Hybrid index", ["BM25 keywords", "+ bge-small dense (Chroma)", "fused with RRF"], "index")
api = box(2, 6, 22, 22, "POST /api/v1/ask", ["question, user_id", "scope: student / staff", "/ public only",
                                            "/api/v1/match/*"], "api")
router = box(30, 6, 22, 22, "Router", ["TF-IDF + LogReg", "sql | record | doc", "match | out of scope",
                                      "entity linker"], "route")
sql = box(57, 1.5, 21, 9.5, "Text-to-SQL", ["SELECT-only, scoped, 1 retry"], "route")
rag = box(57, 12.5, 21, 9.5, "Retrieve + LLM", ["hybrid index + Ollama"], "route")
match = box(57, 23.5, 21, 9.5, "Matcher", ["rules over Records DB"], "route")
nli = box(84, 6, 24, 22, "Grounding", ["NLI fact-check per sentence", "SQL: values vs rows", "drop unsupported",
                                      "confidence < 0.45: abstain"], "check")
out = box(114, 6, 24, 22, "Answer", ["answer", "sources[record_id, snippet]", "confidence",
                                     "<table>:<key> | file#p#c"], "api")

arrow(docs, ingest)
arrow(ingest, recdb)
arrow(ingest, hyb)
arrow(api, router)
arrow(router, sql, from_side="r", to_side="l")
arrow(router, rag, from_side="r", to_side="l")
arrow(router, match, from_side="r", to_side="l")
arrow(sql, nli, from_side="r", to_side="l")
arrow(rag, nli, from_side="r", to_side="l")
arrow(match, nli, from_side="r", to_side="l")
arrow(nli, out)
ax.text(2, -3.5, "No third-party API: Ollama, embeddings and the NLI model are local; the Docker stack runs on an "
              "internal network. Ollama :cloud models are never used.", fontsize=8, color=MUTED)

out_path = Path(__file__).with_name("architecture.png")
fig.savefig(out_path, bbox_inches="tight", facecolor="white")
print(out_path)
