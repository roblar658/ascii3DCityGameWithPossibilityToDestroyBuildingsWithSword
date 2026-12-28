"""Startpunkt for 3D Natt-ASCII Storby (1 024 bygninger, 120+ folk, interioer, HP og sverd)."""

import multiprocessing
import sys

from ascii_city.app import AsciiMetropolisApp


def _get_arg(args, flag, default, cast):
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            try:
                return cast(args[idx + 1])
            except ValueError:
                return default
    return default


def main():
    multiprocessing.freeze_support()
    args = sys.argv[1:]

    rows = max(80, min(240, _get_arg(args, "--rows", 150, int)))
    font_px = max(2, min(12, _get_arg(args, "--font-size", 3, int)))
    seed = _get_arg(args, "--seed", 2026, int)
    use_cache = "--no-cache" not in args
    use_mp = "--single-thread" not in args
    start_micro = "--micro" in args or "--micro-color" in args or "--gdi" in args

    app = AsciiMetropolisApp(
        rows=rows,
        font_px=font_px,
        city_seed=seed,
        use_cache=use_cache,
        use_multiprocessing=use_mp,
        start_micro=start_micro,
    )
    app.run()


if __name__ == "__main__":
    main()
