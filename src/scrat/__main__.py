"""`python -m scrat`: the same as the `scrat` command. The device sync starts its child processes this way."""
import sys

from .cli import main

sys.exit(main())
