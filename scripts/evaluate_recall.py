"""
evaluate_recall.py — Evalúa Recall@k del pipeline RAG.

Mide qué fracción de las preguntas en data/eval/test-queries.json tienen
el documento fuente esperado entre los primeros k resultados recuperados.

Uso:
    python scripts/evaluate_recall.py                      # Recall@3 con Qdrant real
    python scripts/evaluate_recall.py --k 5                 # Recall@5
    python scripts/evaluate_recall.py --min-score 0.3       # Umbral personalizado
    python scripts/evaluate_recall.py --report              # Genera reporte markdown
"""

from __future__ import annotations

import json
import sys
import os
from pathlib import Path

# Añadir raíz del repo al path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.pipelines.rag import retrieve

REPO_ROOT = Path(__file__).resolve().parent.parent
QUERIES_PATH = REPO_ROOT / "data" / "eval" / "test-queries.json"
REPORT_PATH = REPO_ROOT / "docs" / "rag" / "recall-report.md"


def load_queries() -> list[dict]:
    """Carga las preguntas de evaluación."""
    with open(QUERIES_PATH, encoding="utf-8") as f:
        return json.load(f)


def evaluate_recall(k: int = 3, min_score: float = 0.0) -> dict:
    """
    Evalúa Recall@k para todas las queries.

    Returns:
        dict con resultados detallados.
    """
    queries = load_queries()
    total = len(queries)
    hits = 0
    details = []

    for q in queries:
        qid = q["id"]
        question = q["question"]
        expected_source = q["expected_source"]
        expected_keywords = q.get("expected_keywords", [])

        results = retrieve(question, k=k, min_score=min_score)
        retrieved_sources = [r["source"] for r in results]

        # Hit: el chunk esperado está entre los recuperados
        is_hit = expected_source in retrieved_sources
        hit_position = (
            retrieved_sources.index(expected_source) + 1
            if is_hit else None
        )

        # Verificar keywords en los textos recuperados
        retrieved_texts = " ".join(r["text"].lower() for r in results)
        keyword_hits = sum(
            1 for kw in expected_keywords
            if kw.lower() in retrieved_texts
        )

        if is_hit:
            hits += 1

        details.append({
            "id": qid,
            "question": question,
            "expected_source": expected_source,
            "retrieved_sources": retrieved_sources,
            "is_hit": is_hit,
            "hit_position": hit_position,
            "keyword_hits": keyword_hits,
            "total_keywords": len(expected_keywords),
            "num_retrieved": len(results),
        })

    recall = hits / total if total > 0 else 0.0

    return {
        "k": k,
        "min_score": min_score,
        "total_queries": total,
        "hits": hits,
        "recall": round(recall, 4),
        "recall_pct": round(recall * 100, 1),
        "passes_threshold": recall >= 0.80,
        "details": details,
    }


def print_report(results: dict) -> None:
    """Imprime el reporte en consola."""
    print("=" * 70)
    print(f"  EVALUACIÓN RECALL@{results['k']} — TrackFlow RAG")
    print("=" * 70)
    print(f"  Total queries:    {results['total_queries']}")
    print(f"  Hits:             {results['hits']}")
    print(f"  Recall@{results['k']}:          {results['recall_pct']}%")
    print(f"  Umbral mínimo:    {results['min_score']}")
    print(f"  Objetivo (80%):   {'✅ CUMPLE' if results['passes_threshold'] else '❌ NO CUMPLE'}")
    print()

    if not results["details"]:
        return

    print(f"{'ID':<25} {'Esperado':<35} {'Hit':<6} {'Pos':<5} {'Keywords':<10}")
    print("-" * 85)
    for d in results["details"]:
        kw_ratio = f"{d['keyword_hits']}/{d['total_keywords']}"
        pos = str(d["hit_position"]) if d["hit_position"] else "-"
        print(f"{d['id']:<25} {d['expected_source'][:34]:<35} "
              f"{'✅' if d['is_hit'] else '❌':<6} {pos:<5} {kw_ratio:<10}")
    print()


def save_markdown_report(results: dict) -> str:
    """Genera y guarda un reporte markdown."""
    lines = [
        "# Reporte de Recall@k — TrackFlow RAG",
        "",
        f"**Evaluación:** Recall@{results['k']} con umbral `min_score={results['min_score']}`",
        "",
        "## Resultados Globales",
        "",
        "| Métrica | Valor |",
        "|---|---|",
        f"| Total queries | {results['total_queries']} |",
        f"| Hits | {results['hits']} |",
        f"| **Recall@{results['k']}** | **{results['recall_pct']}%** |",
        f"| Objetivo (80%) | {'✅ Cumple' if results['passes_threshold'] else '❌ No cumple'} |",
        f"| Umbral `min_score` | {results['min_score']} |",
        "",
        "## Resultados por Query",
        "",
        "| ID | Pregunta | Fuente Esperada | Hit | Posición | Keywords |",
        "|---|---|:---:|:---:|---:|",
    ]

    for d in results["details"]:
        kw_ratio = f"{d['keyword_hits']}/{d['total_keywords']}"
        pos = str(d["hit_position"]) if d["hit_position"] else "-"
        hit_icon = "✅" if d["is_hit"] else "❌"
        lines.append(
            f"| {d['id']} | {d['question']} | {d['expected_source']} "
            f"| {hit_icon} | {pos} | {kw_ratio} |"
        )

    lines.extend([
        "",
        "## Detalles de Recuperación",
        "",
    ])

    for d in results["details"]:
        lines.append(f"### {d['id']}: {d['question']}")
        lines.append("")
        lines.append(f"- **Fuente esperada:** `{d['expected_source']}`")
        lines.append(f"- **Hit:** {'✅ Sí' if d['is_hit'] else '❌ No'}")
        if d["hit_position"]:
            lines.append(f"- **Posición:** #{d['hit_position']} de {d['num_retrieved']}")
        lines.append(f"- **Keywords encontrados:** {d['keyword_hits']}/{d['total_keywords']}")
        lines.append("- **Fuentes recuperadas:**")
        for i, src in enumerate(d["retrieved_sources"], 1):
            marker = "← esperada" if src == d["expected_source"] else ""
            lines.append(f"  {i}. `{src}` {marker}")
        lines.append("")

    report_content = "\n".join(lines)
    REPORT_PATH.write_text(report_content, encoding="utf-8")
    return str(REPORT_PATH)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Evalúa Recall@k del pipeline RAG")
    parser.add_argument("--k", type=int, default=3, help="Valor de k para Recall@k")
    parser.add_argument("--min-score", type=float, default=0.0,
                        help="Umbral de similitud (0.0 para no filtrar)")
    parser.add_argument("--report", action="store_true",
                        help="Generar reporte markdown en docs/rag/recall-report.md")

    args = parser.parse_args()

    try:
        results = evaluate_recall(k=args.k, min_score=args.min_score)
        print_report(results)

        if args.report:
            path = save_markdown_report(results)
            print(f"Reporte guardado en: {path}")
    except Exception as e:
        print(f"Error durante la evaluación: {e}")
        print()
        print("NOTA: Qdrant debe estar corriendo en localhost:6333 con la colección")
        print("'trackflow_knowledge' indexada. Ejecuta primero:")
        print("  docker compose up -d qdrant")
        print("  python -m data.process.rag")
        sys.exit(1)
