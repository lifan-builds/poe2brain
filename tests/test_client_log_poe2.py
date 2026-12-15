# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from poe2brain.pob.client_log import parse_client_log

# Line shapes copied from a PoE2 1.0 Client.txt (character name replaced). PoE2 logs no
# "You have entered"; each zone change sets the scene source, with "Act N" and "(null)"
# placeholders during the loading transition and "(unknown)" at client startup.
LOG = """2026/12/11 18:31:28 92658140 775ae813 [INFO Client 28680] [SCENE] Set Source [(unknown)]
2026/12/11 19:10:02 95240000 775ae813 [INFO Client 28680] [SCENE] Set Source [Act 1]
2026/12/11 19:10:03 95240100 775ae813 [INFO Client 28680] [SCENE] Set Source [(null)]
2026/12/11 19:10:03 95240200 775ae813 [INFO Client 28680] [SCENE] Set Source [The Grelwood]
2026/12/11 19:12:10 95240500 3ef23181 [INFO Client 28680] #Player: [SCENE] Set Source [Chat]
2026/12/11 19:14:31 95240953 3ef23181 [INFO Client 28680] : ExampleWitch has been slain.
2026/12/11 19:15:02 95241000 775ae813 [INFO Client 28680] [SCENE] Set Source [Act 1]
2026/12/11 19:15:03 95241100 775ae813 [INFO Client 28680] [SCENE] Set Source [(null)]
2026/12/11 19:15:03 95241200 775ae813 [INFO Client 28680] [SCENE] Set Source [Clearfell Encampment]
"""


def test_poe2_scene_lines_are_zone_entries() -> None:
    summary = parse_client_log(LOG)
    assert summary["recent_zones"] == ["The Grelwood", "Clearfell Encampment"]
    # Named deaths stay out of scope: the existing parser treats them as other players.
    assert summary["death_count"] == 0
