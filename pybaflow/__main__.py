"""python -m pybaflow [list | params | run | history | gui]"""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
