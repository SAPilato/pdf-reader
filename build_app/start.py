"""Where the packaged app begins."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # the page-reading helpers start here too
    from reader.__main__ import main

    sys.exit(main())
