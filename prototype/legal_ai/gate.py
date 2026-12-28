"""Access gate. Checked before AND after every request, never cached in a session, so changes apply at once (R2).
In the running system change access through the functions of App (grant, move_team, offboard, add_conflict, decide, revoke): they also lock, save and log."""

import unicodedata

PARTNERS = {"partner.ma": "ma", "partner.dr": "dr", "partner.emp": "emp", "partner.ip": "ip"}  # each opens the audit records of one team
RISK_PARTNER = "risk.partner"  # decides on conflicts and opens every audit record. No role asks questions on a matter


class Withdrawn(PermissionError):
    pass


def number(matter):
    """One form for every spelling of a matter number: `m-2025-014 ` is M-2025-014."""
    return "".join(c for c in unicodedata.normalize("NFKC", str(matter)).casefold() if c.isalnum())


class Gate:
    def __init__(self):
        self.users = {}  # user -> {"team": str, "matters": set}
        self.team_of = {}  # matter -> team
        self.conflicts = set()  # frozenset({matterA, matterB})
        self.history = {}  # user -> every matter ever opened to them. It outlives the matter and the team
        self.decisions = {}  # user -> {conflict: the matter that risk.partner gave back}
        self.withdrawn = {}  # matter -> its line in the withdrawn list. Such a matter never comes back

    def refuse_withdrawn(self, matter):
        for m in self.withdrawn:
            if number(m) == number(matter):
                raise Withdrawn(f"{m} was withdrawn by the client and stays closed")

    # ---- saved between two starts --------------------------------------------------------------------------------
    def dump(self):
        """What the gate has to know after a restart. Who worked on a withdrawn matter and what conflicts with it still
        count, so both go into its line of the withdrawn list. Nothing else names that matter."""
        gone, pairs = self.withdrawn, [sorted(p) for p in self.conflicts]
        decided = sorted([u, *sorted(p), chosen] for u, d in self.decisions.items() for p, chosen in d.items())
        lines = {
            m: {
                **w,
                "opened_by": sorted(u for u, seen in self.history.items() if m in seen),
                "conflicts_with": sorted({o for p in pairs if m in p for o in p if o not in gone}),
                "decisions": [d for d in decided if set(d[1:3]) & gone.keys() == {m}],
            }
            for m, w in gone.items()
        }
        return {
            "users": {u: {"team": d["team"], "matters": sorted(d["matters"])} for u, d in self.users.items()},
            "team_of": self.team_of,
            "history": {u: sorted(seen - gone.keys()) for u, seen in self.history.items()},
            "conflicts": sorted(p for p in pairs if not gone.keys() & set(p)),
            "decisions": [d for d in decided if not gone.keys() & set(d[1:3])],
            "withdrawn": lines,
        }

    def load(self, state):
        self.users = {u: {"team": d["team"], "matters": set(d["matters"])} for u, d in state["users"].items()}
        self.team_of, self.withdrawn = state["team_of"], state["withdrawn"]
        self.history = {u: set(seen) for u, seen in state["history"].items()}
        self.conflicts = {frozenset(p) for p in state["conflicts"]}
        for m, w in self.withdrawn.items():
            for u in w["opened_by"]:
                self.history.setdefault(u, set()).add(m)
            self.conflicts |= {frozenset((m, o)) for o in w["conflicts_with"]}
        for u, a, b, chosen in [*state.get("decisions", []), *(d for w in self.withdrawn.values() for d in w.get("decisions", []))]:
            self.decisions.setdefault(u, {})[frozenset((a, b))] = chosen

    def add_matter(self, matter, team):
        self.team_of[matter] = team

    def add_conflict(self, a, b):
        self.conflicts.add(frozenset((a, b)))

    def add_user(self, user, team):
        if user in PARTNERS or user == RISK_PARTNER:
            raise ValueError(f"{user} is a role, not a lawyer")
        self.users[user] = {"team": team, "matters": set()}

    def against(self, user, matter):
        """Every matter that this lawyer ever opened and that conflicts with this one. Not only today's matters: someone who
        changed teams knows the old ones."""
        return {m for m in self.history.get(user, ()) if frozenset((m, matter)) in self.conflicts}

    def closed(self, user, matter):
        """Worked out anew on every question, so a new conflict counts at once. A decision opens one side of one conflict."""
        decided = self.decisions.get(user, {})
        return any(decided.get(frozenset((m, matter))) != matter for m in self.against(user, matter))

    def _lawyer_and_team(self, user, matter):
        self.refuse_withdrawn(matter)
        if user not in self.users or matter not in self.team_of:
            raise ValueError("there is no " + ("lawyer with this name" if user not in self.users else "open matter with this number"))
        if self.team_of[matter] != self.users[user]["team"]:
            raise PermissionError("matter belongs to another team")

    def grant(self, user, matter):
        self._lawyer_and_team(user, matter)
        if self.closed(user, matter):
            raise PermissionError("conflicting matter: information barrier")
        self.users[user]["matters"].add(matter)
        self.history.setdefault(user, set()).add(matter)

    def decide(self, user, matter):
        """Gives one matter back to a lawyer who had opened both sides. Returns the other sides, which stay closed."""
        self._lawyer_and_team(user, matter)
        against = self.against(user, matter)
        if not against or matter not in self.history.get(user, ()):
            raise ValueError(f"there is nothing to decide: {user} has not opened both sides of a conflict with this matter")
        self.decisions.setdefault(user, {}).update({frozenset((m, matter)): matter for m in against})
        self.users[user]["matters"] = self.users[user]["matters"] - against | {matter}
        return sorted(against)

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
        if not u or matter not in u["matters"] or self.team_of.get(matter) != u["team"] or self.closed(user, matter):
            # the same words for a closed matter, a withdrawn one and one that does not exist
            raise PermissionError(f"{user} may not open {matter}")
