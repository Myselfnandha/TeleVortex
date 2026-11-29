"""
Comprehensive unit & API tests for SeriesTrackerService and `/api/series-tracker` routes.
"""

from __future__ import annotations

import asyncio
import datetime
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["TG_TEST_MODE"] = "1"

from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo

from app.main import app
from app.services.series_tracker import (
    SeriesTrackerService,
    clean_show_title,
    compute_quality_rank,
    parse_episode_release,
)


def _make_video_msg(
    msg_id: int,
    filename: str,
    size: int = 450 * 1024 * 1024,
    width: int = 0,
    height: int = 0,
    date_offset_sec: int = 0,
):
    attrs = [DocumentAttributeFilename(file_name=filename)]
    if width or height:
        attrs.append(DocumentAttributeVideo(duration=1800, w=width, h=height))
    doc = SimpleNamespace(attributes=attrs)
    file_obj = SimpleNamespace(name=filename, size=size, mime_type="video/x-matroska")
    msg_date = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=date_offset_sec)
    return SimpleNamespace(
        id=msg_id,
        media=SimpleNamespace(document=doc),
        document=doc,
        file=file_obj,
        date=msg_date,
    )


def _make_fake_client(my_id: int = 99999, dialogs_data=None, messages_by_chat=None):
    client = MagicMock()
    client.get_me = AsyncMock(return_value=SimpleNamespace(id=my_id, first_name="Tester", username="tester"))
    client.is_user_authorized = AsyncMock(return_value=True)
    client.add_event_handler = MagicMock()
    client.remove_event_handler = MagicMock()

    fwd_counter = {"next": 7000}

    async def _forward(dest, msg_id, from_peer):
        fwd_counter["next"] += 1
        return [SimpleNamespace(id=fwd_counter["next"])]

    client.forward_messages = AsyncMock(side_effect=_forward)
    dialogs = dialogs_data or []
    client.get_dialogs = AsyncMock(return_value=dialogs)

    msgs_map = messages_by_chat or {}

    async def _get_messages(entity, limit=25):
        eid = getattr(entity, "id", entity)
        return list(msgs_map.get(eid, []))[:limit]

    async def _resolve_lookup(k):
        k_clean = str(k).lstrip("@").lower()
        for d in dialogs:
            ent = getattr(d, "entity", None)
            if not ent:
                continue
            uname = (getattr(ent, "username", "") or "").lower().lstrip("@")
            if str(getattr(ent, "id", "")) == str(k) or (uname and uname == k_clean):
                return ent
        return SimpleNamespace(id=k if isinstance(k, int) else 0, title=str(k), username=k_clean)

    client.get_messages = AsyncMock(side_effect=_get_messages)
    client.get_entity = AsyncMock(side_effect=_resolve_lookup)
    client.get_input_entity = AsyncMock(side_effect=_resolve_lookup)
    return client


def test_parse_episode_release_and_show_cleaning():
    p1 = parse_episode_release(
        "SKLink Office Heart Beat (2025) S02 EP 77 80 COMBINED 1080p WEB-DL HEVC.mkv",
        file_size=2_300_000_000,
    )
    assert p1.is_series is True
    assert p1.show_title == "Heart Beat"
    assert p1.normalized_title == "heartbeat"
    assert p1.season == 2
    assert p1.episode_start == 77
    assert p1.episode_end == 80
    assert p1.episode_label == "S02E77-80"
    assert p1.resolution == 1080
    assert "WEB-DL" in p1.quality_label
    assert "HEVC" in p1.quality_label

    # Ensure size unit "700 MB" is not captured as an episode range end
    p2 = parse_episode_release("Heart Beat S03 EP 01 700 MB 720p.mkv", file_size=700_000_000)
    assert p2.season == 3
    assert p2.episode_start == 1
    assert p2.episode_end == 1
    assert p2.resolution == 720

    # Video metadata dimensions should infer resolution when filename lacks resolution text
    _, q_label, _ = compute_quality_rank("Heart Beat S03E02.mp4", file_size=1_200_000_000, video_width=1920, video_height=1080)
    assert "1080p" in q_label

    assert clean_show_title("@MoviesHub Heart.Beat (2025) S03E05") == "Heart Beat"


def test_scan_picks_highest_quality_across_chats_and_upgrades_later(tmp_path):
    async def _run():
        tracker = SeriesTrackerService(db_path=tmp_path / "tracker.db")
        try:
            rule = await tracker.upsert_rule(
                title="Heart Beat",
                last_season=2,
                last_episode=80,
                quality_wait_secs=0,
                auto_notify=True,
                auto_save_me=True,
                auto_download=True,
            )

            ch_low = SimpleNamespace(id=-100111, title="Fast Releases", username="fastrel")
            ch_high = SimpleNamespace(id=-100222, title="HD Hub", username="hdhub")
            dialogs = [
                SimpleNamespace(entity=ch_low, name="Fast Releases", id=-100111),
                SimpleNamespace(entity=ch_high, name="HD Hub", id=-100222),
            ]

            msgs_scan_1 = {
                -100111: [
                    _make_video_msg(10, "Heart Beat S02 EP 80 1080p.mkv"),  # Equal to baseline -> skip
                    _make_video_msg(11, "Heart Beat S03 EP 01 480p.mkv", size=200 * 1024 * 1024),
                    _make_video_msg(12, "True Love S03 EP 01 1080p.mkv", size=900 * 1024 * 1024),  # Unrelated show
                ],
                -100222: [
                    _make_video_msg(21, "SKLink Office Heart Beat (2025) S03 EP 01 720p WEBRip.mkv", size=450 * 1024 * 1024),
                    _make_video_msg(22, "SonyTamizh Heart Beat S03E01 1080p WEB-DL HEVC.mkv", size=850 * 1024 * 1024),
                    _make_video_msg(23, "Heart Beat S03E01 Subtitle.srt", size=50 * 1024),  # Non-video ignored
                ],
            }
            client = _make_fake_client(dialogs_data=dialogs, messages_by_chat=msgs_scan_1)

            emitted = []
            with patch("app.services.series_tracker.send_desktop_notification") as mock_notif, \
                 patch("app.services.series_tracker.auto_send", new=AsyncMock(return_value=("fdm", True))) as mock_fdm, \
                 patch.object(tracker, "_emit_state_update", side_effect=lambda ev, payload, uid: emitted.append((ev, payload))):

                res1 = await tracker.scan_now(client=client)
                assert res1["matched"] == 1
                det = res1["detections"][0]
                assert det["episode_label"] == "S03E01"
                assert det["message_id"] == 22
                assert det["resolution"] == 1080
                assert det["saved_to_me"] is True
                assert det["auto_downloaded"] is True
                assert det["manager_used"] == "fdm"
                assert client.forward_messages.await_count == 1
                assert mock_fdm.await_count == 1
                assert mock_notif.call_count == 1
                assert any(ev == "series_tracker:episode_detected" for ev, _ in emitted)

                # Scan 2: Lower/equal release -> ignored without duplicate forward/FDM
                msgs_scan_1[-100111].append(_make_video_msg(15, "Heart Beat S03E01 720p.mkv", size=400 * 1024 * 1024))
                res2 = await tracker.scan_now(client=client)
                assert res2["matched"] == 0
                assert client.forward_messages.await_count == 1

                # Scan 3: Higher 2160p 4K release arrives -> upgrade!
                msgs_scan_1[-100222].append(_make_video_msg(29, "Heart Beat S03E01 2160p 4K WEB-DL HEVC.mkv", size=2_200_000_000))
                res3 = await tracker.scan_now(client=client)
                assert res3["matched"] == 1
                upgraded = res3["detections"][0]
                assert upgraded["status"] == "upgraded"
                assert upgraded["upgrade_count"] == 1
                assert upgraded["resolution"] == 2160
                assert "1080p" in (upgraded["previous_quality_label"] or "")
                assert client.forward_messages.await_count == 2
                assert mock_fdm.await_count == 2
                assert any(ev == "series_tracker:episode_upgraded" for ev, _ in emitted)

                # Mark watched advances cutoff so rule position tracks S03E01
                watched = await tracker.mark_detection_watched(upgraded["id"])
                assert watched["status"] == "watched"
                updated_rule = await tracker.get_rule(rule["id"])
                assert (updated_rule["last_season"], updated_rule["last_episode"]) == (3, 1)
        finally:
            await tracker.stop()

    asyncio.run(_run())


def test_live_event_processing_and_self_forward_guard(tmp_path):
    async def _run():
        tracker = SeriesTrackerService(db_path=tmp_path / "live.db")
        try:
            await tracker.upsert_rule(
                title="Heart Beat",
                last_season=2,
                last_episode=80,
                quality_wait_secs=0,
                auto_save_me=True,
                auto_download=False,
            )
            client = _make_fake_client(my_id=55555)
            tracker.attach_to_client(client)

            # Live episode missing Sxx ("EP81") continues from S02 -> S02E81
            chat = SimpleNamespace(id=-100999, title="Series Drops", username="seriesdrops")
            ev = SimpleNamespace(
                chat_id=-100999,
                chat=chat,
                message=_make_video_msg(101, "Heart Beat EP81 1080p.mkv", size=600 * 1024 * 1024),
            )
            with patch("app.services.series_tracker.send_desktop_notification"), \
                 patch.object(tracker, "_emit_state_update", new=AsyncMock()):
                matched = await tracker.process_incoming_event(ev, client=client)
                assert matched == 1

            detections = await tracker.list_detections()
            assert len(detections) == 1
            assert detections[0]["episode_label"] == "S02E81"
            fwd_id = detections[0]["saved_me_message_id"]
            assert fwd_id in tracker._our_forwarded_me_ids

            # Replayed forwarded copy in Saved Messages is ignored cleanly
            me_chat = SimpleNamespace(id=55555, first_name="Saved", username="tester")
            self_ev = SimpleNamespace(
                chat_id=55555,
                chat=me_chat,
                message=_make_video_msg(fwd_id, "Heart Beat EP81 1080p.mkv"),
            )
            assert await tracker.process_incoming_event(self_ev, client=client) == 0
        finally:
            await tracker.stop()

    asyncio.run(_run())


def test_single_word_show_and_channel_scope_isolation(tmp_path):
    async def _run():
        tracker = SeriesTrackerService(db_path=tmp_path / "scope.db")
        try:
            await tracker.upsert_rule(
                title="Love",
                last_season=1,
                last_episode=2,
                min_quality=720,
                source_channels=["@LoveChannel"],
                quality_wait_secs=0,
            )

            allowed_ch = SimpleNamespace(id=-100300, title="Love Channel", username="LoveChannel")
            other_ch = SimpleNamespace(id=-100301, title="Other", username="OtherChannel")
            dialogs = [
                SimpleNamespace(entity=other_ch, name="Other", id=-100301),
                SimpleNamespace(entity=allowed_ch, name="Love Channel", id=-100300),
            ]
            msgs = {
                -100301: [_make_video_msg(1, "Love S01E03 1080p.mkv")],  # Wrong channel
                -100300: [
                    _make_video_msg(2, "True Love S01E03 1080p.mkv"),     # Single-word guard: non-match
                    _make_video_msg(3, "Love S01E03 480p.mkv"),          # Below min_quality=720 -> skip
                    _make_video_msg(4, "Love S01E03 720p.mkv"),          # Exact match
                ],
            }
            client = _make_fake_client(dialogs_data=dialogs, messages_by_chat=msgs)

            with patch("app.services.series_tracker.send_desktop_notification"), \
                 patch.object(tracker, "_emit_state_update", new=AsyncMock()):
                res = await tracker.scan_now(client=client)
                assert res["scanned_chats"] == 1
                assert res["matched"] == 1
                assert res["detections"][0]["message_id"] == 4
        finally:
            await tracker.stop()

    asyncio.run(_run())


def test_series_tracker_api_routes_and_auth_gate(tmp_path):
    from app.routes import series_tracker as st_route

    isolated = SeriesTrackerService(db_path=tmp_path / "api_tracker.db")
    fake_client = _make_fake_client(
        dialogs_data=[
            SimpleNamespace(
                entity=SimpleNamespace(id=-100444, title="Cinema Drops", username="cinemadrops"),
                name="Cinema Drops",
                id=-100444,
            )
        ],
        messages_by_chat={
            -100444: [
                _make_video_msg(50, "Heart Beat S03E02 1080p WEB-DL.mkv", size=950 * 1024 * 1024),
            ]
        },
    )

    with patch.object(st_route, "series_tracker", isolated), \
         patch("app.routes.series_tracker._resolve_caller_scope", new=AsyncMock(return_value=("default", fake_client))), \
         patch("app.services.series_tracker.send_desktop_notification"), \
         patch("app.services.series_tracker.auto_send", new=AsyncMock(return_value=("fdm", True))):

        with TestClient(app) as tc:
            # Verify auth gate rejects unauthenticated caller when API_AUTH_TOKEN is active
            with patch("app.auth.API_AUTH_TOKEN", "secret-test-token"):
                unauth = tc.get("/api/series-tracker/state")
                assert unauth.status_code in (401, 403)

            res = tc.post(
                "/api/series-tracker/rules",
                json={
                    "title": "Heart Beat",
                    "last_season": 2,
                    "last_episode": 80,
                    "quality_wait_secs": 0,
                    "auto_save_me": True,
                    "auto_download": False,
                    "scan_now": True,
                },
            )
            assert res.status_code == 200
            body = res.json()
            assert body["success"] is True
            rule_id = body["rule"]["id"]
            assert body["scan"]["matched"] == 1

            state = tc.get("/api/series-tracker/state").json()
            assert len(state["rules"]) == 1
            assert len(state["detections"]) == 1
            det_id = state["detections"][0]["id"]

            dl_res = tc.post(f"/api/series-tracker/detections/{det_id}/actions/download")
            assert dl_res.status_code == 200
            assert dl_res.json()["detection"]["auto_downloaded"] is True

            patch_res = tc.patch(f"/api/series-tracker/rules/{rule_id}", json={"enabled": False})
            assert patch_res.status_code == 200
            assert patch_res.json()["rule"]["enabled"] is False

            del_res = tc.delete(f"/api/series-tracker/rules/{rule_id}")
            assert del_res.status_code == 200
            assert tc.get("/api/series-tracker/rules").json() == []
