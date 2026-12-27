"""Which copy of Deban this is. This file, as it is here, is the released one.

A build made to be tried beside an installed Deban writes its own over it
(scripts/flavor.py), so that the two share no data, no port and no folder.
Nothing here is read from the environment: whoever starts Deban cannot move it.
"""

FLAVOR = "release"
DATA_FOLDER = None          # None: the usual data folder, which MC_DATA_DIR can move
CONNECTOR_PORT = 47651
PAIR_FOLDER = "Deban-Orca"  # where a connected app leaves its one-time file
