# battle_state.py
import random


class BattleState:
    def __init__(self, player_team, bot_team):
        self.player_team = player_team
        self.bot_team = bot_team

        self.active_player_index = 0
        self.active_bot_index = 0

        self.player_hp_pool = [p["stats"]["hp"] for p in player_team]
        self.bot_hp_pool = [p["stats"]["hp"] for p in bot_team]

        # Statut par Pokémon : clé (côté, index) -> "sommeil" | "paralysie" | "gel" | "brule" | "poison"
        self.status = {}
        self.sleep_left = {}  # tours de sommeil restants

    def active_index(self, side):
        return self.active_player_index if side == "player" else self.active_bot_index

    def get_status(self, side):
        return self.status.get((side, self.active_index(side)))

    def apply_status(self, side, name):
        key = (side, self.active_index(side))
        if key in self.status:
            return False
        self.status[key] = name
        if name == "sommeil":
            self.sleep_left[key] = random.randint(1, 3)
        return True

    def clear_status(self, side):
        key = (side, self.active_index(side))
        self.status.pop(key, None)
        self.sleep_left.pop(key, None)

    def effective_speed(self, side):
        mon = self.active_player if side == "player" else self.active_bot
        speed = mon["stats"]["speed"]
        return speed // 2 if self.get_status(side) == "paralysie" else speed

    @property
    def active_player(self):
        return self.player_team[self.active_player_index]

    @property
    def active_bot(self):
        return self.bot_team[self.active_bot_index]

    def is_player_ko(self):
        return self.get_hp("player") <= 0

    def is_bot_ko(self):
        return self.get_hp("bot") <= 0

    def can_switch_player_to(self, new_index: int) -> bool:
        if new_index < 0 or new_index >= len(self.player_team):
            return False
        if new_index == self.active_player_index:
            return False
        return self.player_hp_pool[new_index] > 0

    def switch_player_to(self, new_index: int) -> bool:
        if self.can_switch_player_to(new_index):
            self.active_player_index = new_index
            return True
        return False

    def switch_player(self):
        while self.active_player_index + 1 < len(self.player_team):
            self.active_player_index += 1
            if self.player_hp_pool[self.active_player_index] > 0:
                return True
        return False

    def switch_bot(self):
        while self.active_bot_index + 1 < len(self.bot_team):
            self.active_bot_index += 1
            if self.bot_hp_pool[self.active_bot_index] > 0:
                return True
        return False

    def take_damage(self, target: str, damage: int):
        if target == "player":
            self.player_hp_pool[self.active_player_index] = max(0, self.player_hp_pool[self.active_player_index] - damage)
        elif target == "bot":
            self.bot_hp_pool[self.active_bot_index] = max(0, self.bot_hp_pool[self.active_bot_index] - damage)

    def get_hp(self, target: str):
        if target == "player":
            return self.player_hp_pool[self.active_player_index]
        elif target == "bot":
            return self.bot_hp_pool[self.active_bot_index]
