"""Entry point for python -m adaptive_qa."""

import argparse


def main():
    parser = argparse.ArgumentParser(
        prog="python -m adaptive_qa", description="FastAPI 文档问答"
    )
    parser.add_argument("--fast", action="store_true", help="启动时只生成初答，每题一次 API 请求")
    args = parser.parse_args()
    from .ask import interactive

    interactive("fast" if args.fast else "auto")


if __name__ == "__main__":
    main()
