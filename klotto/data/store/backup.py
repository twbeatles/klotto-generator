from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any, cast

from klotto.config import APP_CONFIG
from klotto.data.store.api import StoreAPI

#: 웹앱(backup/build.js)과 호환되는 백업 버전.
WEBAPP_BACKUP_VERSION = 5


class BackupStoreMixin(StoreAPI):
    def export_backup_payload(self) -> dict[str, Any]:
        state = self.clone_serializable_value(self.state)
        if not isinstance(state, dict):
            state = {}
        settings = state.get("settings") if isinstance(state.get("settings"), dict) else {}
        flat_settings = {
            "theme": state.get("theme", "light"),
            "customProxy": state.get("proxyUrl", ""),
            "strategyPrefs": state.get("strategyPrefs", {}),
        }
        payload: dict[str, Any] = {
            "app": APP_CONFIG["APP_NAME"],
            # 웹앱 normalizeBackupPayload가 읽는 백업 스키마 버전 (1~5).
            "version": WEBAPP_BACKUP_VERSION,
            "appVersion": APP_CONFIG["VERSION"],
            "exportedAt": dt.datetime.now().isoformat(),
            "state": state,
            # ---- 웹앱 평면(flat) 미러: 웹에서 바로 불러올 수 있게 ----
            "favorites": state.get("favorites", []),
            "history": state.get("history", []),
            "ticketBook": state.get("ticketBook", []),
            "campaigns": state.get("campaigns", []),
            "pension720Tickets": state.get("pension720Tickets", []),
            "pension720Campaigns": state.get("pension720Campaigns", []),
            "alertPrefs": state.get("alertPrefs", {}),
            "settings": flat_settings if not settings else settings,
            # 당첨 행은 데스크톱에서 DB에 저장되므로 상태에는 두지 않는다.
            "localUpdates": [],
            "strategyPresets": state.get("strategyPresets", []),
        }
        return payload

    @staticmethod
    def _coerce_state_dict(payload: dict[str, Any]) -> dict[str, Any]:
        """데스크톱 nested/state + 웹앱 flat(v1~v5) 모두 수용."""
        state_value = payload.get("state")
        if isinstance(state_value, dict):
            return dict(state_value)
        base = dict(payload)
        settings = base.get("settings")
        if isinstance(settings, dict):
            if "strategyPrefs" in settings and "strategyPrefs" not in base:
                base["strategyPrefs"] = settings["strategyPrefs"]
            if "customProxy" in settings and "proxyUrl" not in base:
                base["proxyUrl"] = settings["customProxy"]
            if "theme" in settings and "theme" not in base:
                base["theme"] = settings["theme"]
        return base

    def import_backup_payload(
        self,
        payload: dict[str, Any],
        *,
        mode: str = "merge",
        winning_data: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, int]:
        incoming_state = self._coerce_state_dict(payload)
        if not isinstance(incoming_state, dict):
            raise ValueError("백업 형식이 올바르지 않습니다.")
        if isinstance(payload.get("settings"), dict):
            settings = cast(dict[str, Any], payload.get("settings"))
            if (
                isinstance(settings.get("strategyPrefs"), dict)
                and "strategyPrefs" not in incoming_state
            ):
                incoming_state = {
                    **incoming_state,
                    "strategyPrefs": settings["strategyPrefs"],
                }
        normalized = self.merge_state(incoming_state)
        if mode == "overwrite":
            self.state = normalized
        else:
            self.state["favorites"] = [*self.state["favorites"]]
            self.add_favorites_many(normalized["favorites"])
            self.state["history"] = self.merge_history_entries(
                normalized["history"], self.state["history"]
            )
            self.state["ticketBook"] = self.merge_ticket_entries(
                self.state["ticketBook"], normalized["ticketBook"]
            )
            existing_campaign_ids = {item.get("id") for item in self.state["campaigns"]}
            for campaign in normalized["campaigns"]:
                if campaign.get("id") not in existing_campaign_ids:
                    self.state["campaigns"].append(campaign)
            self.state["pension720Tickets"] = self.merge_pension720_tickets(
                self.state["pension720Tickets"], normalized["pension720Tickets"]
            )
            existing_p720_campaign_ids = {
                item.get("id") for item in self.state["pension720Campaigns"]
            }
            for campaign in normalized["pension720Campaigns"]:
                if campaign.get("id") not in existing_p720_campaign_ids:
                    self.state["pension720Campaigns"].append(campaign)
            # Merge mode keeps the live app's own preferences/health and only
            # unions stored data: importing an old backup must not roll back
            # the user's current strategy choices or sync metadata.
            existing_preset_ids = {
                item.get("id") for item in self.state["strategyPresets"]
            }
            for preset in normalized["strategyPresets"]:
                if preset.get("id") not in existing_preset_ids:
                    self.state["strategyPresets"].append(preset)
                    existing_preset_ids.add(preset.get("id"))
            max_presets = int(APP_CONFIG["MAX_STRATEGY_PRESETS"])
            self.state["strategyPresets"] = self.state["strategyPresets"][:max_presets]
        if winning_data:
            self.settle_tickets_if_possible(self.state["ticketBook"], winning_data)
        self.prune_orphan_campaigns(save=False)
        self.prune_pension720_campaigns_without_tickets(save=False)
        self.save()
        result = {
            "favorites": len(self.state["favorites"]),
            "history": len(self.state["history"]),
            "tickets": self.get_total_ticket_count(),
            "campaigns": len(self.state["campaigns"]),
            "pension720Tickets": len(self.state["pension720Tickets"]),
            "pension720Campaigns": len(self.state["pension720Campaigns"]),
        }
        local_updates = payload.get("localUpdates")
        if isinstance(local_updates, list):
            # 웹앱 당첨 행은 DB 동기화로 반영해야 해서 여기서는 개수만 알린다.
            result["webappLocalUpdates"] = len(local_updates)
        return result
