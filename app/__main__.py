"""Command line: python -m app <command>.

serve          run the API (add --reload for development)
migrate        apply database migrations
seed           load taxonomy files, safety files and synthetic seed data
"""

import argparse
import sys

from app.config import StartupRefusedError, check_startup, get_settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    sub.add_parser("migrate", help="apply database migrations")
    seed = sub.add_parser("seed", help="load taxonomy files and synthetic seed data")
    seed.add_argument(
        "--demo-reviews",
        action="store_true",
        help="also add synthetic reviews from two seed clinicians, for demos",
    )
    args = parser.parse_args()

    settings = get_settings()
    if args.command == "serve":
        try:
            check_startup(settings)
        except StartupRefusedError as exc:
            # Print the reason and nothing else, then exit with an error code.
            print(str(exc), file=sys.stderr)
            sys.exit(1)
        import uvicorn

        uvicorn.run(
            "app.main:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
    elif args.command == "migrate":
        from app.migrate import upgrade_to_head

        upgrade_to_head(settings.database_url)
        print("Database is at the latest migration.")
    elif args.command == "seed":
        from app.db import make_engine, make_session_factory
        from app.seed import seed_all

        factory = make_session_factory(make_engine(settings.database_url))
        with factory() as db:
            for line in seed_all(db, settings, demo_reviews=args.demo_reviews):
                print(line)


if __name__ == "__main__":
    main()
