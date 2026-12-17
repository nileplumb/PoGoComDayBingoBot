"""Who may approve screenshots the bot is unsure about: roles and/or individual users.

Set in Discord with /bingoadmin staff add (no IDs to hunt for) or by pasting IDs into config/community.yaml. Members with the
Manage Server permission can always approve.
"""

from __future__ import annotations

from .store import JsonStore


class StaffRegistry:
    def __init__(self, store: JsonStore, config: dict | None = None) -> None:
        self.store = store
        config = config or {}
        self.config_roles = {int(r) for r in config.get("staff_role_ids") or []}
        self.config_users = {int(u) for u in config.get("staff_user_ids") or []}

    def _stored(self, guild: int, kind: str) -> set[int]:
        return {int(x) for x in (self.store.get("staff", str(guild), kind, default=[]) or [])}

    def add(self, guild: int, kind: str, target_id: int) -> bool:
        assert kind in ("roles", "users")
        current = self._stored(guild, kind)
        if target_id in current:
            return False
        self.store.set("staff", str(guild), kind, sorted(current | {target_id}))
        return True

    def remove(self, guild: int, kind: str, target_id: int) -> bool:
        current = self._stored(guild, kind)
        if target_id not in current:
            return False
        self.store.set("staff", str(guild), kind, sorted(current - {target_id}))
        return True

    def roles(self, guild: int) -> set[int]:
        return self._stored(guild, "roles") | self.config_roles

    def users(self, guild: int) -> set[int]:
        return self._stored(guild, "users") | self.config_users

    def is_staff(self, guild: int, user_id: int, role_ids: list[int] | set[int], is_admin: bool = False) -> bool:
        return is_admin or user_id in self.users(guild) or bool(self.roles(guild) & set(role_ids))
