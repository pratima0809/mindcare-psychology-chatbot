"""Standalone CLI script to test Stage 3 (safety check, RAG answering, fallback).

Usage:
    python -m rag.cli_chat
    python -m rag.cli_chat --message "I failed my exam and feel hopeless"
"""

from __future__ import annotations

import argparse

from rag.pipeline import handle_chat


def print_result(result) -> None:
    print(f"\n[Mode: {result.mode.upper()} | Crisis: {result.crisis_triggered} | "
          f"Fallback: {result.fallback_used} | Category: {result.matched_category} | "
          f"Score: {result.score}]")
    print("-" * 72)
    print(result.answer)
    if result.sources:
        print("\nSources:")
        for src in result.sources:
            print(f"  - {src['source']} ({src['category']}, score={src['score']:.4f})")
    print("-" * 72)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Test safety check, RAG retrieval answering, and fallback via CLI."
    )
    parser.add_argument("--message", "-m", type=str, help="Single message to test")
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="Disable general AI fallback for this test run",
    )
    args = parser.parse_args()

    if args.message:
        result = handle_chat(
            args.message,
            fallback_enabled=not args.no_fallback,
        )
        print_result(result)
        return

    print("Interactive Psychology Support CLI (type 'exit' to quit)")
    history: list[dict[str, str]] = []
    while True:
        try:
            user_input = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break
        if not user_input or user_input.lower() in {"exit", "quit"}:
            print("Goodbye.")
            break

        result = handle_chat(
            user_input,
            history=history,
            fallback_enabled=not args.no_fallback,
        )
        print_result(result)
        history.append({"role": "user", "content": user_input})
        history.append({"role": "assistant", "content": result.answer})


if __name__ == "__main__":
    main()
