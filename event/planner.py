import asyncio
import random
import re
from datetime import date, datetime, timedelta

import pytz

from BDD.event_status_db import is_event_active, set_event_active, load_planner_state, save_planner_state
from event.event_climatique import _climate_loop
from event.event_rocket import open_rocket_event, rocket_cooldown_remaining
from event.forme_regionale import activate_forme_regionale, deactivate_forme_regionale
from utils import is_croco

TIMEZONE = pytz.timezone("Europe/Paris")
HOURLY_CHANCE = 0.9  # chaque heure, 70 % de chance qu'un event se lance (même si un est déjà actif)
WEEK = timedelta(days=7)  #7 days     # durée climat / raid / formes régionales
RAID_HOUR = 20
TICK_SECONDS = 30
WEEKLY_POOL = ["climat", "raid", "rocket", "forme_regionale"]

# État en mémoire, copie de la table planner_state : rechargé au démarrage, sauvegardé à chaque changement.
state = {"started": False, "next_draw": None, "current": None, "ends_at": None, "raid_day": None, "draws": 0, "forced": None}


def _now():
    return datetime.now(TIMEZONE)


def _save():
    save_planner_state({
        "next_draw": state["next_draw"].isoformat() if state["next_draw"] else None,
        "current": state["current"],
        "ends_at": state["ends_at"].isoformat() if state["ends_at"] else None,
        "raid_day": state["raid_day"].isoformat() if state["raid_day"] else None,
        "draws": state["draws"],
        "forced": state["forced"],
    })


def _load():
    saved = load_planner_state()
    if not saved:
        return
    state.update(
        next_draw=datetime.fromisoformat(saved["next_draw"]) if saved["next_draw"] else None,
        current=saved["current"],
        ends_at=datetime.fromisoformat(saved["ends_at"]) if saved["ends_at"] else None,
        raid_day=date.fromisoformat(saved["raid_day"]) if saved["raid_day"] else None,
        draws=saved["draws"],
        forced=saved["forced"],
    )


def _restore_effects(bot):
    """Relance au démarrage ce que la semaine en cours active en mémoire (climat, formes régionales)."""
    if not state["current"] or not state["ends_at"] or state["ends_at"] <= _now():
        return  # rien en cours, ou semaine finie pendant l'arrêt : la boucle la termine
    if state["current"] == "climat":
        _start_climate(bot)
    elif state["current"] == "forme_regionale":
        activate_forme_regionale(bot)


def _climate_running(bot):
    task = getattr(bot, "_climate_task", None)
    return task is not None and not task.done()


def _start_climate(bot):
    bot.climate_enabled = True
    if not _climate_running(bot):
        bot._climate_task = asyncio.create_task(_climate_loop(bot, TIMEZONE))


def _stop_climate(bot):
    task = getattr(bot, "_climate_task", None)
    if task is not None:
        task.cancel()
    bot._climate_task = None
    bot.climate_enabled = False
    bot.climate_state = {"time_of_day": "day", "active_event": None, "event_ends_at": None}


def _end_current(bot):
    """Termine la semaine en cours (climat ou raid). Renvoie son nom, ou None."""
    name = state["current"]
    if name == "climat":
        _stop_climate(bot)
    elif name == "forme_regionale":
        deactivate_forme_regionale(bot)
    state["current"] = None
    state["ends_at"] = None
    _save()
    return name


async def _draw(bot, channel):
    _end_current(bot)
    # Rocket jamais au premier tirage (et pas pendant son cooldown)
    no_rocket = state["draws"] == 0 or rocket_cooldown_remaining() is not None
    pool = [e for e in WEEKLY_POOL if e != "rocket" or not no_rocket]
    choice = state["forced"] or random.choice(pool)  # forced : choisi par !prochainevent
    state["forced"] = None
    state["draws"] += 1

    if choice == "climat":
        _start_climate(bot)
        state.update(current="climat", ends_at=_now() + WEEK)
        await channel.send("🌦️ **Semaine climat !** Les changements climatiques sont actifs pendant 1 semaine.")
    elif choice == "raid":
        state.update(current="raid", ends_at=_now() + WEEK)
        await channel.send(f"⚔️ **Semaine raid !** Un raid est lancé tous les jours à {RAID_HOUR}h pendant 1 semaine.")
    elif choice == "forme_regionale":
        if activate_forme_regionale(bot):
            state.update(current="forme_regionale", ends_at=_now() + WEEK)
            await channel.send("🌺 **Semaine Formes régionales !** Les Pokémon Alola et Galar apparaissent pendant 1 semaine.")
        else:
            await channel.send("❌ Semaine Formes régionales annulée : les json Alola/Galar sont introuvables ou vides.")
    elif choice == "rocket":
        # Rocket : fenêtre de 1 mois gérée par open_rocket_event (annonce comprise)
        await open_rocket_event(channel)
    _save()


async def planner_loop(bot, channel_id):
    """Gère le tirage horaire (70 %), la fin des semaines, le climat et le raid de 20h."""
    if state["started"]:
        return
    state["started"] = True

    await bot.wait_until_ready()
    _load()
    _restore_effects(bot)
    channel = bot.get_channel(channel_id)
    if channel is None:
        print(f"[PLANNER] Salon introuvable (id={channel_id}), planning désactivé.")
        return

    last_roll = _now().replace(minute=0, second=0, microsecond=0)  # pas de jet pour l'heure en cours au démarrage

    while not bot.is_closed():
        now = _now()

        if state["current"] and now >= state["ends_at"]:
            name = _end_current(bot)
            await channel.send(f"🏁 Fin de la semaine **{name}**.")

        hour = now.replace(minute=0, second=0, microsecond=0)
        if state["forced"] and now >= state["next_draw"]:
            await _draw(bot, channel)  # tirage forcé par !prochainevent
        elif hour != last_roll:
            last_roll = hour
            if random.random() < HOURLY_CHANCE:
                await _draw(bot, channel)

        # Garde-fou : le climat ne tourne que pendant sa semaine
        if state["current"] != "climat" and _climate_running(bot):
            _stop_climate(bot)

        # Raid à 20h, uniquement pendant la semaine raid (un seul par jour)
        if state["current"] == "raid" and now.hour == RAID_HOUR and state["raid_day"] != now.date():
            state["raid_day"] = now.date()
            _save()
            asyncio.ensure_future(bot.run_raid())

        await asyncio.sleep(TICK_SECONDS)


def _parse_quand(texte):
    """'maintenant', '30m' / '2h' / '3j' (dans X), ou 'JJ/MM HH:MM' (heure de Paris). None si invalide ou passé."""
    if texte == "maintenant":
        return _now()
    m = re.fullmatch(r"(\d+)([mhj])", texte)
    if m:
        n = int(m[1])
        delta = {"m": timedelta(minutes=n), "h": timedelta(hours=n), "j": timedelta(days=n)}[m[2]]
        return _now() + delta
    try:
        when = TIMEZONE.localize(datetime.strptime(f"{texte} {_now().year}", "%d/%m %H:%M %Y"))
    except ValueError:
        return None
    return when if when > _now() else None


def setup_planner(bot):
    @bot.command(name="prochainevent")
    @is_croco()
    async def prochainevent(ctx, nom: str, quand: str = "maintenant"):
        """Choisit le prochain event et l'heure du tirage (climat, raid, rocket, forme_regionale ; quand : maintenant, 30m, 2h, 3j ou JJ/MM HH:MM)."""
        if nom not in WEEKLY_POOL:
            await ctx.send(f"❌ Event inconnu. Choix : {', '.join(WEEKLY_POOL)}")
            return
        when = _parse_quand(quand)
        if when is None:
            await ctx.send("❌ Heure invalide. Exemples : `maintenant`, `30m`, `2h`, `3j`, `25/12 20:00`.")
            return
        state["forced"] = nom
        state["next_draw"] = when
        _save()
        await ctx.send(f"✅ Prochain event : **{nom}**, tirage prévu le {when.strftime('%d/%m à %H:%M')}.")

    @bot.command(name="finevent")
    @is_croco()
    async def finevent(ctx):
        """Termine la semaine en cours (climat, raid, formes régionales). Pour Rocket : !finrocket."""
        name = _end_current(bot)
        if name is None:
            await ctx.send("❌ Aucune semaine en cours.")
            return
        await ctx.send(f"🏁 Semaine **{name}** terminée.")

    @bot.command(name="finrocket")
    @is_croco()
    async def finrocket(ctx):
        """Met fin à Rocket tout de suite : active = FALSE dans event_status."""
        set_event_active("rocket", False)
        await ctx.send(f"🏁 Rocket terminé. Actif en base : {is_event_active('rocket')}.")

    @bot.command(name="statutevent")
    @is_croco()
    async def statutevent(ctx):
        """Affiche l'event en cours et le prochain tirage."""
        current = state["current"] or ("rocket" if is_event_active("rocket") else "aucun")
        if state["forced"]:
            when = state["next_draw"].strftime("%d/%m %H:%M") if state["next_draw"] else "non planifié"
            await ctx.send(f"📅 En cours : **{current}**\n⏭️ Prochain : **{state['forced']}** (tirage prévu {when})")
        else:
            await ctx.send(f"📅 En cours : **{current}**\n⏭️ Prochain : **tirage aléatoire** (chaque heure, {HOURLY_CHANCE:.0%} de chance)")
