
import json
import os
import random
import time

import discord
from discord.ui import View, Button

from new_db import get_new_captures, save_new_capture
from utils import generate_ivs, apply_ivs

STARTER_CHOICES = 3 # nombre de choix
SHINY_RATE = 1 / 6  # taux de shiny 
STARTER_COOLDOWN = 5 * 3600  # secondes avant de pouvoir relancer !starter après un choix non fait
# shortcut: cooldown en mémoire, perdu au redémarrage du bot, stocker en base si ça doit tenir
_starter_blocked_until = {}  # user_id (str) -> timestamp
_json_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "json")
_json_path = os.path.join(_json_dir, "starters.json")
_shiny_json_path = os.path.join(_json_dir, "starter_shiny.json")


def load_starters() -> list:
    with open(_json_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_shiny_starters() -> dict:
    # Index par nom de base (sans "_shiny") : même espèce que starters.json, sprite shiny
    with open(_shiny_json_path, "r", encoding="utf-8") as f:
        return {p["name"].removesuffix("_shiny"): p for p in json.load(f)}


def starter_embed(poke: dict, is_shiny: bool) -> discord.Embed:
    s = poke["stats"]
    embed = discord.Embed(
        title=f"{'✨ ' if is_shiny else ''}{poke['name'].removesuffix('_shiny')}",
        color=0xF1C40F if is_shiny else 0x5865F2,
    )
    embed.set_image(url=poke["image"])
    embed.add_field(name="Type", value=", ".join(t.capitalize() for t in poke["type"]), inline=True)
    embed.add_field(name="Attaques", value="\n".join(poke["attacks"]), inline=True)
    embed.add_field(
        name="Stats",
        value=(f"PV {s['hp']} · Attaque {s['attack']} · Défense {s['defense']} · "
               f"Atk. Spé {s['special_attack']} · Déf. Spé {s['special_defense']} · Vitesse {s['speed']}"),
        inline=False,
    )
    return embed


class StarterButton(Button):
    def __init__(self, poke: dict):
        super().__init__(label=poke["name"], style=discord.ButtonStyle.primary)
        self.poke = poke

    async def callback(self, interaction: discord.Interaction):
        view: StarterView = self.view
        if interaction.user.id != view.user_id:
            await interaction.response.send_message("❌ Ce choix n'est pas pour toi.", ephemeral=True)
            return
        user_id = str(interaction.user.id)
        # Re-vérifié au clic : deux !starter ouverts en parallèle ne doivent pas donner deux Pokémon
        if get_new_captures(user_id):
            await interaction.response.send_message("❌ Tu as déjà un Pokémon.", ephemeral=True)
            return
        ivs = generate_ivs()
        save_new_capture(user_id, self.poke["name"], ivs, apply_ivs(self.poke["stats"], ivs), self.poke)
        for item in view.children:
            item.disabled = True
        view.stop()
        await interaction.response.edit_message(
            content=f"🎉 Tu as choisi **{self.poke['name']}** ! Il rejoint ton équipe.", view=view
        )


class StarterView(View):
    def __init__(self, user_id: int, choices: list):
        super().__init__(timeout=120)
        self.user_id = user_id
        for poke in choices:
            self.add_item(StarterButton(poke))

    async def on_timeout(self):
        # on_timeout n'est appelé que si aucun choix n'a été fait (view.stop() sinon)
        _starter_blocked_until[str(self.user_id)] = time.time() + STARTER_COOLDOWN
        for item in self.children:
            item.disabled = True


def setup_starter(bot):
    starters = load_starters()
    shiny_starters = load_shiny_starters()

    @bot.command(name="starter")
    async def starter(ctx):
        """Choisis ton Pokémon de départ parmi 3 au hasard (uniquement si tu n'en as aucun)."""
        if get_new_captures(str(ctx.author.id)):
            await ctx.send(f"❌ {ctx.author.mention}, tu as déjà un Pokémon : `!starter` est réservé aux joueurs sans Pokémon.")
            return
        until = _starter_blocked_until.get(str(ctx.author.id), 0)
        if time.time() < until:
            minutes = int((until - time.time()) // 60)
            await ctx.send(f"⏳ {ctx.author.mention}, tu n'as rien choisi la dernière fois : reviens dans {minutes // 60}h{minutes % 60:02d}.")
            return
        if not starters:
            await ctx.send("❌ Aucun Pokémon de départ n'est configuré (json/starters.json).")
            return
        # Chaque choix peut sortir en shiny : le roll est fait ici, donc affichage et sauvegarde concordent
        choices = []  # (poke, is_shiny)
        for p in random.sample(starters, min(STARTER_CHOICES, len(starters))):
            is_shiny = random.random() < SHINY_RATE and p["name"] in shiny_starters
            choices.append((shiny_starters[p["name"]] if is_shiny else p, is_shiny))
        await ctx.send(
            f"🎁 {ctx.author.mention}, choisis ton Pokémon de départ (2 minutes) :",
            embeds=[starter_embed(p, s) for p, s in choices],
            view=StarterView(ctx.author.id, [p for p, _ in choices]),
        )
