"""The KiPI version Coppernicus's KiPI-specific speed-ups and seams were written for.

``fast_trim``, ``ground_terminal``, ``superlu_order`` and the meshing registry
(``meshing.registry``) replace or hook KiPI's private functions. Each checks, before it goes
in, that the running KiPI is this one and that the functions it replaces have the expected
signatures; on any other KiPI it stays out (a warning and KiPI's own path, or an error where
falling back would change results without a word). A move to another KiPI changes this one
constant, after checking that nothing those seams replace changed.
"""

#: The KiPI the seams were written for (``kipi.__version__``; pinned in pyproject.toml).
KIPI_VERSION = "1.0.2"
