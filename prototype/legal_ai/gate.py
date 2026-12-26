"""Access gate. Checked before AND after every request, never cached in a session, so changes apply at once (R2).
In the running system change access through App.grant, App.move_team, App.offboard and App.revoke: they also lock, save and log."""
import unicodedata


class Withdrawn(PermissionError):
    pass


def number(matter):
    """One form for every spelling of a matter number: `m-2025-014 ` is M-2025-014."""
    return "".join(c for c in unicodedata.normalize("NFKC", str(matter)).casefold() if c.isalnum())


class Gate:
    def __init__(self):
        self.users = {}         # user -> {"team": str, "matters": set}
        self.team_of = {}       # matter -> team
        self.conflicts = set()  # frozenset({matterA, matterB})
        self.history = {}       # user -> every matter ever opened to them. It outlives the matter and the team
        self.withdrawn = {}     # matter -> its line in the withdrawn list. Such a matter never comes back

    def refuse_withdrawn(self, matter):
        for m in self.withdrawn:
            if number(m) == number(matter):
                raise Withdrawn(f"{m} was withdrawn by the client and stays closed")

    # ---- saved between two starts --------------------------------------------------------------------------------
    def dump(self):
        """What the gate has to know after a restart. Who worked on a withdrawn matter and what conflicts with it still
        count, so both go into its line of the withdrawn list. Nothing else names that matter."""
        gone, pairs = self.withdrawn, [sorted(p) for p in self.conflicts]
        lines = {m: {**w, "opened_by": sorted(u for u, seen in self.history.items() if m in seen),
                     "conflicts_with": sorted({o for p in pairs if m in p for o in p if o not in gone})} for m, w in gone.items()}
        return {"users": {u: {"team": d["team"], "matters": sorted(d["matters"])} for u, d in self.users.items()},
                "team_of": self.team_of, "history": {u: sorted(seen - gone.keys()) for u, seen in self.history.items()},
                "conflicts": sorted(p for p in pairs if not gone.keys() & set(p)), "withdrawn": lines}

    def load(self, state):
        self.users = {u: {"team": d["team"], "matters": set(d["matters"])} for u, d in state["users"].items()}
        self.team_of, self.withdrawn = state["team_of"], state["withdrawn"]
        self.history = {u: set(seen) for u, seen in state["history"].items()}
        self.conflicts = {frozenset(p) for p in state["conflicts"]}
        for m, w in self.withdrawn.items():
            for u in w["opened_by"]:
                self.history.setdefault(u, set()).add(m)
            self.conflicts |= {frozenset((m, o)) for o in w["conflicts_with"]}

    def add_matter(self, matter, team):
        self.team_of[matter] = team

    def add_conflict(self, a, b):
        self.conflicts.add(frozenset((a, b)))

    def add_user(self, user, team):
        self.users[user] = {"team": team, "matters": set()}

    def grant(self, user, matter):
        self.refuse_withdrawn(matter)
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

    def withdraw(self, matter, line):
        self.withdrawn.setdefault(matter, line)
        self.team_of.pop(matter, None)
        for u in self.users.values():
            u["matters"].discard(matter)

    def check(self, user, matter):
        u = self.users.get(user)
        if not u or matter not in u["matters"] or self.team_of.get(matter) != u["team"]:
            raise PermissionError(f"{user} may not open {matter}")
