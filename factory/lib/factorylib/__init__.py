"""Code Factory's commands share. Each module does one thing and says what it offers at its top.

A command finds this package from its own real path, so it works from any folder and through a
link:

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

`factory/bin/ghapp` and `factory/bin/update` never import it: they must run alone.
"""
