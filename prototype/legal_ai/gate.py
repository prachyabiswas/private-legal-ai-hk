"""Access gate. Checked before AND after every request, never cached in a session, so changes apply at once (R2).
In the running system change access through App.grant, App.move_team, App.offboard and App.revoke: they also lock and log."""


class Gate:
    def __init__(self):
        self.users = {}         # user -> {"team": str, "matters": set}
        self.team_of = {}       # matter -> team
        self.conflicts = set()  # frozenset({matterA, matterB})
        self.history = {}       # user -> every matter ever opened to them. It outlives the matter and the team

    def add_matter(self, matter, team):
        self.team_of[matter] = team

    def add_conflict(self, a, b):
        self.conflicts.add(frozenset((a, b)))

    def add_user(self, user, team):
        self.users[user] = {"team": team, "matters": set()}

    def grant(self, user, matter):
        u = self.users[user]
        if self.team_of[matter] != u["team"]:
            raise PermissionError("matter belongs to another team")
        for m in self.history.get(user, set()):     # not only today's matters: someone who changed teams knows the old ones
            if frozenset((m, matter)) in self.conflicts:
                raise PermissionError("conflicting matter: information barrier")
        u["matters"].add(matter)
        self.history.setdefault(user, set()).add(matter)

    def move_team(self, user, new_team):
        u = self.users[user]
        u["team"] = new_team
        u["matters"] = {m for m in u["matters"] if self.team_of[m] == new_team}

    def offboard_user(self, user):
        """Immediately revoke all access when a lawyer leaves the firm (R2)."""
        self.users.pop(user, None)

    def revoke_matter_everywhere(self, matter):
        for u in self.users.values():
            u["matters"].discard(matter)

    def check(self, user, matter):
        u = self.users.get(user)
        if not u or matter not in u["matters"] or self.team_of.get(matter) != u["team"]:
            raise PermissionError(f"{user} may not open {matter}")
