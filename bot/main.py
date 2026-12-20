# Il faut que je reorganise ce script (un jour)

import asyncio
import io
from zoneinfo import ZoneInfo
import random
import traceback
import sqlite3
import unicodedata
import discord
from discord import app_commands
from discord.ext import commands
import requests
from mots.mots import mots_fr
from mots.secret import mots_fr as mots_volaille
from mots.dico import dico_fr
from config import DEVMODE, DEV_TOKEN, RE_TOKEN, DEV_ID, BLACKLIST
CHANNEL_NAME = "botus"

def normalize(text: str) -> str:
    return ''.join(
        c for c in unicodedata.normalize('NFD', text.lower())
        if unicodedata.category(c) != 'Mn'
    )


###### DB #######

############################################J########################
# Crée les tables et les collumns de la db si elles n'existent pas #
####################################################################

conn = sqlite3.connect("botus.db")
c = conn.cursor()

# Fonction qui verifie si une colonne existe dans une table
def column_exists(cursor, table_name, column_name):
    cursor.execute("PRAGMA table_info({})".format(table_name))
    columns = cursor.fetchall()
    for column in columns:
        if column[1] == column_name:
            return True
    return False

def create_db():
    # Créer les table "servers" et "users" si elles n'existent pas déjà
    c.execute("CREATE TABLE IF NOT EXISTS servers (server_id INTEGER PRIMARY KEY, prefix TEXT)")
    print(column_exists(c, "servers", "channel_id"))
    c.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, wins INTEGER)")

    # Créer les collumns de "servers" si elles n'existent pas déjà
    if not column_exists(c, "servers", "channel_id"):
        c.execute("ALTER TABLE servers ADD COLUMN channel_id INTEGER")

    if not column_exists(c, "servers", "quoifeur"):
        c.execute("ALTER TABLE servers ADD COLUMN quoifeur INTEGER")

    if not column_exists(c, "servers", "parties"):
        c.execute("ALTER TABLE servers ADD COLUMN parties INTEGER")

    if not column_exists(c, "servers", "mot"):
        c.execute("ALTER TABLE servers ADD COLUMN mot TEXT")

    if not column_exists(c, "servers", "tries"):
        c.execute("ALTER TABLE servers ADD COLUMN tries INTEGER")

    if not column_exists(c, "servers", "guessed_letters"):
        c.execute("ALTER TABLE servers ADD COLUMN guessed_letters TEXT")

    if not column_exists(c, "servers", "correct_letters"):
        c.execute("ALTER TABLE servers ADD COLUMN correct_letters TEXT")

    if not column_exists(c, "servers", "secret"):
        c.execute("ALTER TABLE servers ADD COLUMN secret BIT default 0")

    if not column_exists(c, "servers", "word_length"):
        c.execute("ALTER TABLE servers ADD COLUMN word_length INTEGER DEFAULT 0")

    if not column_exists(c, "servers", "volaille"):
        c.execute("ALTER TABLE servers ADD COLUMN volaille INTEGER DEFAULT 0")

    if not column_exists(c, "servers", "server_wins"):
        c.execute("ALTER TABLE servers ADD COLUMN server_wins INTEGER DEFAULT 0")

    conn.commit()

    # Créer les collums d'users si elles n'existent pas déjà

    if not column_exists(c, "users", "loses"):
        c.execute("ALTER TABLE users ADD COLUMN loses INTEGER")

    c.execute("""CREATE TABLE IF NOT EXISTS user_server_wins (
        user_id INTEGER,
        server_id INTEGER,
        wins INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, server_id)
    )""")

    c.execute("CREATE TABLE IF NOT EXISTS blacklist (user_id INTEGER PRIMARY KEY)")

    # Tickets de bug : relais = 1 si la personne n'est pas sur le serveur support (échange par MP)
    c.execute("""CREATE TABLE IF NOT EXISTS tickets (
        channel_id INTEGER PRIMARY KEY,
        user_id INTEGER,
        origin_guild_id INTEGER,
        relais INTEGER DEFAULT 0,
        ouvert INTEGER DEFAULT 1,
        cree TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

    # Derniers mots tirés par serveur, pour ne pas les retirer trop tôt (voir new_word)
    c.execute("""CREATE TABLE IF NOT EXISTS mots_joues (
        server_id INTEGER,
        mot TEXT
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS mots_joues_server ON mots_joues (server_id)")

    conn.commit()

###### FIN DB #######

create_db()

blacklisted_users = set(BLACKLIST)
blacklisted_users.update(row[0] for row in c.execute("SELECT user_id FROM blacklist").fetchall())

###### FONCTIONS #######

async def resetTries(guild_id):
    c.execute("UPDATE servers SET tries=0 WHERE server_id=?", (guild_id,))
    conn.commit()

async def add_tries(guild_id):
    c.execute("UPDATE servers SET tries=tries+1 WHERE server_id=?", (guild_id,))
    conn.commit()
    
async def get_parties(guild_id):
    c.execute("SELECT parties FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        parties = 0
        c.execute("INSERT INTO servers (server_id, parties) VALUES (?, ?)", (guild_id, parties))
        conn.commit()
    else:
        parties = row[0]
    return parties

async def add_partie(guild_id):
    await get_parties(guild_id)
    c.execute("UPDATE servers SET parties=parties+1 WHERE server_id=?", (guild_id,))
    conn.commit()

async def get_wins(user_id):
    c.execute("SELECT wins FROM users WHERE user_id=?", (user_id,))
    row = c.fetchone()
    if row is None:
        wins = 0
        c.execute("INSERT INTO users (user_id, wins) VALUES (?, ?)", (user_id, wins))
        conn.commit()
    else:
        wins = row[0]
    return wins
    
async def reset_wins(user_id):
    c.execute("UPDATE users SET wins=0 WHERE user_id=?", (user_id,))
    conn.commit()

async def get_loses(user_id):
    c.execute("SELECT loses FROM users WHERE user_id=?", (user_id,))
    row = c.fetchone()
    if row is None:
        loses = 0
        c.execute("INSERT INTO users (user_id, loses) VALUES (?, ?)", (user_id, loses))
        conn.commit()
    else:
        loses = row[0]
    return loses

async def add_win(user_id):
    await get_wins(user_id)
    c.execute("UPDATE users SET wins=COALESCE(wins,0)+1 WHERE user_id=?", (user_id,))
    conn.commit()

async def add_lose(user_id):
    await get_loses(user_id)
    c.execute("UPDATE users SET loses=COALESCE(loses,0)+1 WHERE user_id=?", (user_id,))
    conn.commit()

async def add_server_win(guild_id):
    c.execute("UPDATE servers SET server_wins=COALESCE(server_wins,0)+1 WHERE server_id=?", (guild_id,))
    conn.commit()

async def get_server_wins(guild_id):
    c.execute("SELECT server_wins FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    return (row[0] or 0) if row else 0

async def add_user_server_win(user_id, guild_id):
    c.execute("""INSERT INTO user_server_wins (user_id, server_id, wins) VALUES (?, ?, 1)
                 ON CONFLICT(user_id, server_id) DO UPDATE SET wins=wins+1""", (user_id, guild_id))
    conn.commit()

async def get_server_leaderboard(guild_id, bot):
    leaderboard = ""
    c.execute("SELECT user_id, wins FROM user_server_wins WHERE server_id=? AND wins > 0 ORDER BY wins DESC LIMIT ?", (guild_id, TOP))
    rows = c.fetchall()
    for i, row in enumerate(rows, 1):
        wins = row[1]
        leaderboard += f"**{i}.** {await nom_utilisateur(bot, row[0])} : {wins} victoire{'s' if wins > 1 else ''}\n"
    return leaderboard if leaderboard else "Aucune victoire enregistrée sur ce serveur!"

async def get_global_leaderboard(bot):
    leaderboard = ""
    c.execute("SELECT user_id, wins FROM users WHERE wins IS NOT NULL AND wins > 0 ORDER BY wins DESC LIMIT ?", (TOP,))
    rows = c.fetchall()
    for i, row in enumerate(rows, 1):
        wins = row[1]
        leaderboard += f"**{i}.** {await nom_utilisateur(bot, row[0])} : {wins} victoire{'s' if wins > 1 else ''}\n"
    return leaderboard if leaderboard else "Aucune victoire enregistrée pour l'instant!"


async def game_status(guild_id):
    word = str(await get_mot(guild_id))
    word_status = ""
    word_status += '(' + str(len(word)) + ' lettres) : \n'
    word_status += ' :regional_indicator_' + word[0].lower() + ': '  # affiche la première lettre du mot
    for pos in range(1,len(word)):
        if word[pos] in await get_guessed_letters(guild_id):
            word_status += ' :regional_indicator_' + word[pos].lower() + ': '
        else:
            word_status += ' :black_large_square: '
    return word_status

async def get_users(bot):
    # récupère l'ID et le pseudonyme des utilisateurs
    c.execute("SELECT user_id FROM users")
    rows = c.fetchall()
    users = []
    for row in rows:
        user = bot.get_user(row[0])
        users.append((row[0], user.name if user else "?"))
    return users


async def get_servers(bot):
    # récupère l'ID et le nom des serveurs
    c.execute("SELECT server_id FROM servers")
    rows = c.fetchall()
    servers = []
    for row in rows:
        guild = bot.get_guild(row[0])
        servers.append((row[0], guild.name if guild else "(Botus n'y est plus)"))
    return servers

# Récupère le préfixe du serveur
async def get_prefix(guild_id):
    c.execute("SELECT prefix FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        prefix = "$"
        c.execute("INSERT INTO servers (server_id, prefix) VALUES (?, ?)", (guild_id, prefix))
        conn.commit()
    else:
        prefix = row[0]
    return prefix

# Recupère le channel_id du serveur
async def get_channel_id(guild_id):
    c.execute("SELECT channel_id FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        channel_id = None
        c.execute("INSERT INTO servers (server_id, channel_id) VALUES (?, ?)", (guild_id, channel_id))
        conn.commit()
    else:
        channel_id = row[0]
    return channel_id

# Recuperer le mot du serveur
async def get_mot(guild_id) -> str:
    c.execute("SELECT mot FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None or row[0] is None:
        # Pas encore de partie sur ce serveur (avant, le mot devenait "none") :
        # new_word crée la ligne (via add_partie) et tire un mot.
        return await new_word(guild_id)
    return str(row[0])

async def add_mot(guild_id, mot):
    c.execute("UPDATE servers SET mot=? WHERE server_id=?", (mot, guild_id))
    c.execute("UPDATE servers SET correct_letters=? WHERE server_id=?", (mot, guild_id))
    conn.commit()

# Recupere les lettres correctes
async def get_correct_letters(guild_id):
    c.execute("SELECT correct_letters FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        correct_letters = ""
        c.execute("INSERT INTO servers (server_id, correct_letters) VALUES (?, ?)", (guild_id, correct_letters))
        conn.commit()
    else:
        correct_letters = row[0]
    return correct_letters

async def reset_correct_letters(guild_id):
    c.execute("UPDATE servers SET correct_letters=? WHERE server_id=?", ("", guild_id))
    conn.commit()

# Recuperer les lettres déjà essayées
async def get_guessed_letters(guild_id):
    c.execute("SELECT guessed_letters FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        guessed_letters = ""
        c.execute("INSERT INTO servers (server_id, guessed_letters) VALUES (?, ?)", (guild_id, guessed_letters))
        conn.commit()
    else:
        guessed_letters = row[0]
    return guessed_letters

async def add_guessed_letters(guild_id, letter):
    c.execute("UPDATE servers SET guessed_letters=? WHERE server_id=?", (letter, guild_id))
    conn.commit()

async def reset_guessed_letters(guild_id):
    c.execute("UPDATE servers SET guessed_letters=? WHERE server_id=?", ("", guild_id))
    conn.commit()

# Recupere le nombre de tries
async def get_tries(guild_id):
    c.execute("SELECT tries FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        tries = 0
        c.execute("INSERT INTO servers (server_id, tries) VALUES (?, ?)", (guild_id, tries))
        conn.commit()
    else:
        tries = row[0]
    return tries

# Recupère l'option quoifeur du serveur
async def get_quoifeur(guild_id):
    c.execute("SELECT quoifeur FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    if row is None:
        quoifeur = 0
        c.execute("INSERT INTO servers (server_id, quoifeur) VALUES (?, ?)", (guild_id, quoifeur))
        conn.commit()
    else:
        quoifeur = row[0]
    return quoifeur

async def get_secret(guild_id):
    c.execute("SELECT secret FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    return (row[0] or 0) if row else 0

async def set_secret(guild_id, value):
    c.execute("UPDATE servers SET secret=? WHERE server_id=?", (value, guild_id))
    conn.commit()

async def get_volaille(guild_id):
    c.execute("SELECT volaille FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    return (row[0] or 0) if row else 0

async def get_word_length(guild_id):
    c.execute("SELECT word_length FROM servers WHERE server_id=?", (guild_id,))
    row = c.fetchone()
    return (row[0] or 0) if row else 0

# Crée la ligne du serveur si besoin (sinon les UPDATE ne font rien)
async def ensure_server(guild_id):
    c.execute("INSERT OR IGNORE INTO servers (server_id) VALUES (?)", (guild_id,))
    conn.commit()

# Nom d'un utilisateur, depuis le cache si possible
async def nom_utilisateur(bot, user_id):
    user = bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return f"Utilisateur {user_id}"
    return user.name

# Discord limite un message à 2000 caractères : on découpe aux retours à la ligne
async def send_long(channel, text):
    text = str(text)
    while len(text) > 2000:
        cut = text.rfind("\n", 0, 2000)
        if cut <= 0:
            cut = 2000
        await channel.send(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        await channel.send(text)

TOP = 10  # lignes affichées par classement

# Réponse quand une commande de jeu est lancée hors du salon de jeu
async def salon_incorrect(guild_id):
    channel_id = await get_channel_id(guild_id)
    if bot.get_channel(channel_id) is None:
        # Salon supprimé, ou que Botus ne peut plus voir (rôles du serveur
        # modifiés) : il ne reçoit plus les propositions. Avant : « le channel
        # defini est #inconnu », et le bot semblait ne plus répondre du tout.
        return ("Je n'ai plus accès au salon de jeu (supprimé, ou je ne peux plus le voir) : "
                "un admin doit me donner accès à ce salon, ou en choisir un autre avec `/set`.")
    return f"Channel incorrect!, le channel defini est <#{channel_id}>"

ADHELP = """:spy: Commandes secretes :spy: (<id> = id du serveur, par défaut le serveur courant)

**Stats** : $adstats, $adcountusers, $adcountservers, $adcountgames, $advotes, $adgetusers, $adgetservers
**Partie** : $admot <id>, $adwin <id>, $adlose <id>, $adreset <id> (essais à 6), $adviewtries <id>, $adviewguessed <id>, $adresetguessed <id>, $adletters <id>, $adresetletters <id> (répare le mot à trouver)
**Joueurs** : $adaddwins @membre, $adblacklist <user_id>, $adunblacklist <user_id>
**Serveur** : $adcreate, $adset, $adgetchannelid, $adquoifeur on|off, $advolaille <id>, $adjoinserver <id>
**Bot** : $adsay <texte>, $adstatus <texte>, $adrestart / $adstop (redémarre), $adhelp
**Tickets** : $ticket <user_id> [contexte] (ouvre un ticket pour quelqu'un) ; dans un salon ticket : $fermer [raison], un message qui commence par // n'est pas transmis"""

###### FIN FONCTIONS #######

intents = discord.Intents.default()
intents.message_content = True
intents.messages = True

if DEVMODE:
    TOKEN=DEV_TOKEN
else:
    TOKEN=RE_TOKEN

# Anti-répétition : un mot tiré sur un serveur n'y ressort pas avant
# HISTORIQUE autres tirages, ou avant que la moitié des mots possibles
# (à cette longueur) soit passée si la liste est plus petite.
HISTORIQUE = 1000
HISTORIQUE_GARDE = 2000  # lignes gardées par serveur dans mots_joues

_listes_normalisees = {}

def tirer_mot(guild_id, word_list, length=0):
    if id(word_list) not in _listes_normalisees:
        _listes_normalisees[id(word_list)] = sorted({normalize(w) for w in word_list})
    tous = _listes_normalisees[id(word_list)]
    pool = [w for w in tous if len(w) == length] if length > 0 else tous
    pool = pool or tous
    pool_set = {*pool}  # (set() est masqué par la commande /set)
    c.execute("SELECT mot FROM mots_joues WHERE server_id=? ORDER BY rowid DESC LIMIT ?",
              (guild_id, HISTORIQUE_GARDE))
    recents = [r[0] for r in c.fetchall() if r[0] in pool_set]
    recents = {*recents[:min(HISTORIQUE, len(pool) // 2)]}
    candidats = [w for w in pool if w not in recents] or pool
    word = random.choice(candidats)
    c.execute("INSERT INTO mots_joues (server_id, mot) VALUES (?, ?)", (guild_id, word))
    c.execute("""DELETE FROM mots_joues WHERE server_id=? AND rowid NOT IN (
                 SELECT rowid FROM mots_joues WHERE server_id=? ORDER BY rowid DESC LIMIT ?)""",
              (guild_id, guild_id, HISTORIQUE_GARDE))
    conn.commit()
    return word

async def new_word(guild_id, override_length=None):
    volaille = await get_volaille(guild_id)
    length = override_length if override_length is not None else await get_word_length(guild_id)
    word_list = mots_volaille if volaille else mots_fr
    word = tirer_mot(guild_id, word_list, length)
    await reset_correct_letters(guild_id)
    await reset_guessed_letters(guild_id)
    await resetTries(guild_id)
    await add_mot(guild_id, word)
    await add_partie(guild_id)
    await set_secret(guild_id, 0)
    return word

bot = commands.Bot(command_prefix="$", intents=intents, help_command=None)

# (Utilisé avant comme décorateur, ce qui ne branchait rien : la blacklist
# ne s'appliquait pas aux slash commands.)
async def global_interaction_check(interaction: discord.Interaction) -> bool:
    if interaction.user.id in blacklisted_users:
        await interaction.response.send_message("Vous êtes banni de Botus.", ephemeral=True)
        return False
    return True

bot.tree.interaction_check = global_interaction_check

async def get_bot():
    return bot


# Confirme la connexion
@bot.event
async def on_ready():
    print('Logged in as', bot.user)
    await bot.get_channel(1092509916238979182).send("Bot démarré avec succès!")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {synced} commands.")
    except Exception as e:
        print(f"Failed to sync commands: {e}")
    await bot.change_presence(activity=discord.Game(name='Bo bo botus!'))

# Commandes
    
@bot.tree.command(name='invite', description='Envoie le lien d\'invitation du bot')
async def invite(ctx):
    await ctx.response.send_message("Pour inviter Botus, utilisez ce lien: https://discord.com/api/oauth2/authorize?client_id=1086344574689095741&permissions=8&scope=applications.commands%20bot", ephemeral=True)

@bot.tree.command(name='ping', description='Affiche la latence du bot')
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.response.send_message(f"Pong! Latence: {latency}ms")

@bot.tree.command(name='start', description='Démarre une partie (optionnel : choisir le nombre de lettres)')
@app_commands.guild_only()
async def start(ctx, nb_lettres: int | None = None):
    if nb_lettres is not None and (nb_lettres < 2 or nb_lettres > 20):
        await ctx.response.send_message("Nombre de lettres invalide! (entre 2 et 20)", ephemeral=True)
        return
    if await get_channel_id(ctx.guild.id) is None:
        await ctx.response.send_message("Veuillez définir un channel avec la commande `set`", ephemeral=True)
    elif await get_channel_id(ctx.guild.id) == ctx.channel.id:
        await new_word(ctx.guild.id, override_length=nb_lettres)
        await ctx.response.send_message('Nouveau mot ' + await game_status(ctx.guild.id))
    else:
        await ctx.response.send_message(await salon_incorrect(ctx.guild.id), ephemeral=True)

@bot.tree.command(name='fin', description='Termine une partie')
@app_commands.guild_only()
async def fin(ctx):
    if await get_channel_id(ctx.guild.id) is None:
        await ctx.response.send_message("Veuillez définir un channel avec la commande `set`")
    elif await get_channel_id(ctx.guild.id) == ctx.channel.id:
        mot = str(await get_mot(ctx.guild.id)).upper()
        await new_word(ctx.guild.id)
        new_mot = str(await get_mot(ctx.guild.id))
        await ctx.response.send_message('Le mot etait "' + mot + '".\nNouveau mot (' + str(len(new_mot)) + ' lettres) : \n' + await game_status(ctx.guild.id))
    else:
        await ctx.response.send_message(await salon_incorrect(ctx.guild.id), ephemeral=True)

@bot.tree.command(name='quoifeur', description='Active/Désactive le quoifeur')
@app_commands.checks.has_permissions(administrator=True)
@discord.app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def quoifeur(ctx, arg: str):
    valid_args = {'on': 1, 'off': 0}
    if arg not in valid_args:
        await ctx.response.send_message('Argument invalide! (on/off)', ephemeral=True)
        return
    quoifeur = valid_args[arg]
    guild_id = ctx.guild.id
    await ensure_server(guild_id)
    c.execute("UPDATE servers SET quoifeur=? WHERE server_id=?", (quoifeur, guild_id))
    conn.commit()
    await ctx.response.send_message(f"Quoifeur {'activé' if quoifeur else 'désactivé'}!")

@bot.tree.command(name='longueur', description='Définit la longueur des mots (0 = aléatoire)')
@app_commands.checks.has_permissions(administrator=True)
@discord.app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def longueur(ctx, taille: int):
    if taille < 0 or taille > 20:
        await ctx.response.send_message('Taille invalide! (0-20, 0 = aléatoire)', ephemeral=True)
        return
    guild_id = ctx.guild.id
    await ensure_server(guild_id)
    c.execute("UPDATE servers SET word_length=? WHERE server_id=?", (taille, guild_id))
    conn.commit()
    if taille == 0:
        await ctx.response.send_message("Longueur des mots : aléatoire. Le prochain mot appliquera ce réglage.")
    else:
        await ctx.response.send_message(f"Longueur des mots définie sur **{taille}** lettres. Le prochain mot appliquera ce réglage.")

@bot.tree.command(name='set', description='Définit le channel de jeu')
@app_commands.checks.has_permissions(administrator=True)
@discord.app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def set(ctx, channel: discord.TextChannel):
    guild_id = ctx.guild.id
    channel_id = channel.id
    await ensure_server(guild_id)
    c.execute("UPDATE servers SET channel_id=? WHERE server_id=?", (channel_id, guild_id))
    conn.commit()
    await ctx.response.send_message(f"Channel de jeu mis à jour: {channel}")

@bot.tree.command(name='create', description='Crée le channel de jeu')
@app_commands.checks.has_permissions(administrator=True)
@discord.app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def create(ctx):
    guild = ctx.guild
    existing_channel = discord.utils.get(guild.channels, name=CHANNEL_NAME)
    if not existing_channel:
        print(f'Creation du channel {CHANNEL_NAME}')
        try:
            channel = await guild.create_text_channel(CHANNEL_NAME)
        except discord.Forbidden:
            await ctx.response.send_message("Je n'ai pas la permission de créer un salon.", ephemeral=True)
            return
        await ensure_server(guild.id)
        c.execute("UPDATE servers SET channel_id=? WHERE server_id=?", (channel.id, guild.id))
        conn.commit()
        await ctx.response.send_message(f"Salon {channel.mention} créé et défini comme salon de jeu!")
    else:
        await ctx.response.send_message('Le channel existe déjà!', ephemeral=True)
        
@bot.tree.command(name="setmot", description="Impose le mot à deviner (hors classement)")
@app_commands.checks.has_permissions(administrator=True)
@discord.app_commands.default_permissions(administrator=True)
@app_commands.guild_only()
async def setmot(ctx, mot: str):
    if len(mot) < 2 or len(mot) > 20 or not mot.isalpha():
        await ctx.response.send_message("Mot invalide! Le mot doit avoir entre 2 et 20 lettres (lettres uniquement).", ephemeral=True)
        return
    guild_id = ctx.guild.id
    await add_mot(guild_id, normalize(mot))
    await resetTries(guild_id)
    await reset_guessed_letters(guild_id)
    await set_secret(guild_id, 1)
    await ctx.channel.send(await game_status(guild_id))
    await ctx.response.send_message(f"Le mot a été défini sur '{mot.upper()}' ! (cette partie ne compte pas dans le classement)", ephemeral=True)

async def lien_serveur(ctx):
    """Serveur et salon du signalement, avec une invitation pour que les devs puissent y aller."""
    if ctx.guild is None:
        return "Message privé (pas de serveur)"
    lignes = [f"{ctx.guild.name} (`{ctx.guild.id}`)"]
    if ctx.channel is not None:
        lignes.append(f"Salon : https://discord.com/channels/{ctx.guild.id}/{ctx.channel.id}")
    try:
        # 7 jours, pour laisser le temps aux devs de regarder
        invite = await ctx.channel.create_invite(max_age=7 * 24 * 3600, unique=False, reason="Signalement de bug Botus")
        lignes.append(f"Invitation (7 jours) : {invite.url}")
    except (discord.HTTPException, AttributeError):
        lignes.append("Invitation impossible (permission manquante)")
    return "\n".join(lignes)

###### TICKETS #######
# /bug ouvre un salon « bug-<pseudo> » dans la catégorie support (CATEGORIE_TICKETS) du serveur support
# (celui du salon BUG_CHANNEL). Si la personne est membre du serveur support, elle
# est ajoutée au salon. Sinon, le bot relaie : MP de la personne -> salon, messages
# des devs dans le salon -> MP (texte et pièces jointes). Un message qui commence
# par // reste entre devs. « $fermer [raison] » dans le salon ferme le ticket :
# l'échange est recopié dans le salon des bugs, puis le salon est supprimé.

BUG_CHANNEL = 1090643512220983346
DEV_ROLE = 1090635527058898944
SUPPORT_INVITE = "https://discord.gg/4M6596sjZa"
CATEGORIE_TICKETS = 1090643278732468245  # catégorie support
CATEGORIE_SECOURS = "Tickets"  # créée si la catégorie support est introuvable
PARIS = ZoneInfo("Europe/Paris")
TAILLE_MAX = 10 * 1024 * 1024  # au-delà, la pièce jointe est transmise en lien

def ticket_ouvert_de(user_id):
    """(channel_id, relais) du ticket ouvert le plus récent de la personne, ou None."""
    return c.execute("SELECT channel_id, relais FROM tickets WHERE user_id=? AND ouvert=1 ORDER BY cree DESC, rowid DESC LIMIT 1", (user_id,)).fetchone()

def ticket_du_salon(channel_id):
    """(user_id, relais) si le salon est un ticket ouvert, sinon None."""
    return c.execute("SELECT user_id, relais FROM tickets WHERE channel_id=? AND ouvert=1", (channel_id,)).fetchone()

def peut_gerer_ticket(member):
    return member.id in DEV_ID or any(r.id == DEV_ROLE for r in getattr(member, "roles", []))

async def pieces_jointes(attachments):
    """Fichiers à renvoyer tels quels, et liens pour ceux trop gros ou illisibles."""
    files, liens = [], []
    for a in attachments:
        if a.size <= TAILLE_MAX:
            try:
                files.append(await a.to_file())
                continue
            except discord.HTTPException:
                pass
        liens.append(a.url)
    return files, liens

async def envoyer(dest, texte, files):
    """Texte (découpé si besoin) puis pièces jointes, à un salon ou un utilisateur."""
    if files and len(texte) <= 2000:
        await dest.send(texte, files=files)
        return
    await send_long(dest, texte)
    if files:
        await dest.send(files=files)

async def ouvrir_ticket(user):
    """Renvoie (salon, nouveau, membre_du_support)."""
    support = bot.get_channel(BUG_CHANNEL).guild

    existant = ticket_ouvert_de(user.id)
    if existant is not None:
        salon = support.get_channel(existant[0])
        if salon is not None:
            return salon, False, existant[1] == 0
        # salon supprimé à la main : on considère le ticket fermé
        c.execute("UPDATE tickets SET ouvert=0 WHERE channel_id=?", (existant[0],))
        conn.commit()

    try:
        membre = support.get_member(user.id) or await support.fetch_member(user.id)
    except discord.NotFound:
        membre = None

    acces = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True)
    overwrites = {
        support.default_role: discord.PermissionOverwrite(view_channel=False),
        support.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True, manage_channels=True, manage_permissions=True),
    }
    role = support.get_role(DEV_ROLE)
    if role is not None:
        overwrites[role] = acces

    categorie = support.get_channel(CATEGORIE_TICKETS)
    if not isinstance(categorie, discord.CategoryChannel):
        categorie = discord.utils.get(support.categories, name=CATEGORIE_SECOURS)
    if categorie is None:
        categorie = await support.create_category(CATEGORIE_SECOURS, overwrites=overwrites, reason="Tickets de bug Botus")
    if membre is not None:
        overwrites[membre] = acces

    salon = await support.create_text_channel(
        f"bug-{user.name}"[:100],
        category=categorie,
        overwrites=overwrites,
        topic=f"Ticket de {user.name} ({user.id}) — " + ("membre du serveur" if membre else "relais par MP : vos messages lui sont transmis, sauf ceux qui commencent par //") + ". $fermer [raison] pour fermer.",
        reason=f"Signalement de bug de {user.name}",
    )
    c.execute("INSERT INTO tickets (channel_id, user_id, origin_guild_id, relais) VALUES (?, ?, ?, ?)", (salon.id, user.id, None, 0 if membre else 1))
    conn.commit()
    return salon, True, membre is not None

@bot.tree.command(name='bug', description='Signale un bug (ouvre un ticket avec les développeurs)')
@app_commands.describe(message="Description du bug", capture="Capture d'écran (optionnel)")
async def bug(ctx, message: str, capture: discord.Attachment | None = None):
    await ctx.response.defer(ephemeral=True)
    serveur = await lien_serveur(ctx)
    entete = f"**BUG REPORT DE {ctx.user.display_name}** ({ctx.user.mention}, `{ctx.user.id}`)\n\n**SERVEUR**\n{serveur}\n\n**MESSAGE**\n{message}"
    files, liens = await pieces_jointes([capture] if capture else [])
    if liens:
        entete += "\n" + "\n".join(liens)

    try:
        salon, nouveau, membre = await ouvrir_ticket(ctx.user)
    except Exception as e:
        # Repli : l'ancien signalement dans le salon des bugs
        traceback.print_exception(e)
        await envoyer(bot.get_channel(BUG_CHANNEL), f"<@&{DEV_ROLE}>\n{entete}\n\n(ticket impossible à créer : {e})", files)
        await ctx.followup.send('Le bug a été signalé, merci!', ephemeral=True)
        return

    if nouveau:
        await envoyer(salon, f"<@&{DEV_ROLE}>\n{entete}", files)
        await bot.get_channel(BUG_CHANNEL).send(f"Nouveau ticket de **{ctx.user.display_name}** : {salon.mention}")
    else:
        await envoyer(salon, f"**Nouveau signalement dans ce ticket**\n{entete}", files)

    if membre:
        await ctx.followup.send(f"Le bug a été signalé, merci! Suis la discussion avec les développeurs ici : {salon.mention}", ephemeral=True)
        return

    if nouveau:
        try:
            await ctx.user.send(
                "🐞 **Ton signalement de bug a bien été reçu !**\n"
                "Les développeurs de Botus vont te répondre ici, en message privé. "
                "Tu peux leur écrire directement dans cette conversation (texte et images)."
            )
        except discord.HTTPException:
            await salon.send(f"⚠️ Impossible d'envoyer un MP à {ctx.user.name} : ses messages privés sont fermés.")
            await ctx.followup.send(
                "Le bug a été signalé, merci! Mais je ne peux pas t'envoyer de message privé : "
                f"ouvre tes MP pour que les développeurs puissent te répondre, ou rejoins le serveur support : {SUPPORT_INVITE}",
                ephemeral=True,
            )
            return
    await ctx.followup.send("Le bug a été signalé, merci! Les développeurs vont te répondre en message privé : tu peux leur écrire directement là-bas.", ephemeral=True)

async def archiver_ticket(salon, user_id, par, raison):
    """Recopie tout l'échange du ticket dans le salon des bugs : un fichier texte,
    puis les pièces jointes (republiées, car leurs liens meurent avec le salon)."""
    lignes, pieces = [], []
    async for m in salon.history(limit=None, oldest_first=True):
        heure = m.created_at.astimezone(PARIS).strftime("%d/%m/%Y %H:%M")
        texte = m.content
        for a in m.attachments:
            texte += f"\n    [pièce jointe : {a.filename}]"
            pieces.append(a)
        lignes.append(f"[{heure}] {m.author.display_name} : {texte}")
    entete = f"Ticket {salon.name} (personne : {user_id}), fermé par {par.display_name}" + (f" — raison : {raison}" if raison else "")
    fichier = discord.File(io.BytesIO((entete + "\n\n" + "\n".join(lignes) + "\n").encode("utf-8")), filename=f"{salon.name}.txt")
    bug_channel = bot.get_channel(BUG_CHANNEL)
    await bug_channel.send(
        f"🔒 Ticket **{salon.name}** de <@{user_id}> fermé par {par.mention}" + (f"\nRaison : {raison}" if raison else "")
        + f"\n{len(lignes)} message(s), {len(pieces)} pièce(s) jointe(s).",
        file=fichier,
        allowed_mentions=discord.AllowedMentions.none(),
    )
    files, liens = await pieces_jointes(pieces)
    for i in range(0, len(files), 10):  # 10 fichiers max par message
        await bug_channel.send(files=files[i:i + 10])
    if liens:
        await send_long(bug_channel, "Pièces jointes trop grosses (liens) :\n" + "\n".join(liens))

async def fermer_ticket(salon, user_id, par, raison):
    # D'abord l'archive : si elle échoue, on ne supprime rien.
    try:
        await archiver_ticket(salon, user_id, par, raison)
    except Exception as e:
        traceback.print_exception(e)
        await salon.send(f"⚠️ Impossible de recopier l'historique dans le salon des bugs ({e}) : ticket laissé ouvert.")
        return
    c.execute("UPDATE tickets SET ouvert=0 WHERE channel_id=?", (salon.id,))
    conn.commit()
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await user.send(f"✅ Ton ticket Botus a été fermé par {par.display_name}." + (f"\nRaison : {raison}" if raison else "") + "\nSi le problème revient, refais `/bug`.")
    except discord.HTTPException:
        pass
    try:
        await salon.delete(reason=f"Ticket fermé par {par.display_name}")
    except discord.HTTPException as e:
        await salon.send(f"⚠️ Ticket fermé et archivé, mais salon non supprimé : {e}")

async def gerer_ticket(message):
    """Relais et commandes des tickets. Renvoie True si le message est traité."""
    if message.author.bot:
        return False

    # MP de la personne -> son salon ticket
    if message.guild is None:
        if message.content.startswith('$'):
            return False
        t = ticket_ouvert_de(message.author.id)
        salon = bot.get_channel(t[0]) if t else None
        if salon is None:
            return False
        files, liens = await pieces_jointes(message.attachments)
        texte = f"**{message.author.display_name}** (MP) : {message.content}" + "".join("\n" + l for l in liens)
        try:
            await envoyer(salon, texte, files)
            await message.add_reaction('✅')
        except discord.HTTPException:
            await message.add_reaction('⚠️')
        return True

    # Message dans un salon ticket
    t = ticket_du_salon(message.channel.id)
    if t is None:
        return False
    user_id, relais = t
    mots = message.content.split()
    if mots[:1] == ['$fermer']:
        if peut_gerer_ticket(message.author):
            await fermer_ticket(message.channel, user_id, message.author, message.content[len('$fermer'):].strip())
        return True
    if not relais or message.content.startswith(('$', '//')):
        return False
    files, liens = await pieces_jointes(message.attachments)
    texte = f"**{message.author.display_name}** (support Botus) : {message.content}" + "".join("\n" + l for l in liens)
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await envoyer(user, texte, files)
        await message.add_reaction('✅')
    except discord.HTTPException:
        await message.add_reaction('⚠️')
        await message.channel.send("⚠️ Message non transmis : la personne a fermé ses MP (ou bloqué Botus).")
    return True

###### FIN TICKETS #######

@bot.tree.command(name='suggest', description='Suggère une nouvelle fonctionnalité')
@app_commands.guild_only()
async def suggest(ctx, message: str):
    await bot.get_channel(1090643533922304041).send("**<@&1090635527058898944>\nSUGGESTION DE " + str(ctx.user.display_name) + " DANS LE SERVEUR **__" + ctx.guild.name + "__\n\n**MESSAGE**\n" + message)
    await ctx.response.send_message('La suggestion a été envoyée, merci!', ephemeral=True)

@bot.tree.command(name='mot', description='Affiche le mot en cours')
@app_commands.guild_only()
async def mot(ctx):
    if await get_channel_id(ctx.guild.id) is None:
        await ctx.response.send_message("Veuillez définir un channel avec la commande `set`", ephemeral=True)
    elif await get_channel_id(ctx.guild.id) == ctx.channel.id:
        status = await game_status(ctx.guild.id)
        await ctx.response.send_message(status)
    else:
        await ctx.response.send_message(await salon_incorrect(ctx.guild.id), ephemeral=True)

@bot.tree.command(name='bobo', description='Botus!')
async def bobo(ctx):
    await ctx.response.send_message('Botus!', ephemeral=True)

@bot.tree.command(name='stats', description='Affiche vos statistiques')
@app_commands.guild_only()
async def stats(ctx):
    if await get_channel_id(ctx.guild.id) is None:
        await ctx.response.send_message("Veuillez définir un channel avec la commande `set`", ephemeral=True)
    elif await get_channel_id(ctx.guild.id) == ctx.channel.id:
        if await get_wins(ctx.user.id) is None:
            await ctx.response.send_message('Vous n\'avez pas encore de victoires!')
        else:
            wins = await get_wins(ctx.user.id) or 0
            loses = await get_loses(ctx.user.id) or 0
            await ctx.response.send_message(f'Vous avez **{wins}** victoire{"s" if wins > 1 else ""} et **{loses}** défaite{"s" if loses > 1 else ""}.')
    else:
        await ctx.response.send_message(await salon_incorrect(ctx.guild.id), ephemeral=True)

@bot.tree.command(name='classement', description='Affiche le classement du serveur')
@app_commands.guild_only()
async def classement(ctx):
    if await get_channel_id(ctx.guild.id) is None:
        await ctx.response.send_message("Veuillez définir un channel avec la commande `set`", ephemeral=True)
    elif await get_channel_id(ctx.guild.id) == ctx.channel.id:
        server_wins = await get_server_wins(ctx.guild.id)
        header = f'**CLASSEMENT DU SERVEUR** — {server_wins} victoire{"s" if server_wins > 1 else ""} au total\n\n'
        await ctx.response.send_message(header + await get_server_leaderboard(ctx.guild.id, bot))
    else:
        await ctx.response.send_message(await salon_incorrect(ctx.guild.id), ephemeral=True)

@bot.tree.command(name='global', description='Affiche le classement global tous serveurs confondus')
@app_commands.guild_only()
async def global_classement(ctx):
    if await get_channel_id(ctx.guild.id) is None:
        await ctx.response.send_message("Veuillez définir un channel avec la commande `set`", ephemeral=True)
    elif await get_channel_id(ctx.guild.id) == ctx.channel.id:
        c.execute("SELECT server_id, server_wins FROM servers WHERE server_wins > 0 ORDER BY server_wins DESC")
        servers_section = ""
        nb = 0
        for row in c.fetchall():
            guild = bot.get_guild(row[0])
            if guild is None:  # Botus n'y est plus
                continue
            wins = row[1]
            servers_section += f"**{guild.name}** — {wins} victoire{'s' if wins > 1 else ''}\n"
            nb += 1
            if nb >= TOP:
                break
        players_section = await get_global_leaderboard(bot)
        msg = "**CLASSEMENT GLOBAL**\n\n"
        if servers_section:
            msg += f"**Serveurs :**\n{servers_section}\n"
        msg += f"**Top joueurs :**\n{players_section}"
        await ctx.response.send_message(msg)
    else:
        await ctx.response.send_message(await salon_incorrect(ctx.guild.id), ephemeral=True)

@bot.tree.command(name='support', description='Envoie le lien du serveur support')
async def support(ctx):
    await ctx.response.send_message('Voici le lien du serveur Botus! : https://discord.gg/4M6596sjZa', ephemeral=True)
    
@bot.tree.command(name='help', description='Affiche la liste des commandes')
async def help(ctx):

    perms = getattr(ctx.user, "guild_permissions", None)  # absent en message privé
    is_admin = bool(perms and perms.administrator)

    embed = discord.Embed(title="Liste des commandes !", color=discord.Color.blue())

    if is_admin:
        embed.add_field(name="Commandes Admins", value="`set` : définir le channel de jeu\n`create` : créer le channel de jeu\n`quoifeur (on/off)` : activer/désactiver le quoifeur\n`longueur <n>` : forcer une longueur de mot (0 = aléatoire)\n`setmot <mot>` : imposer un mot (hors classement)", inline=False)

    embed.add_field(name="Commandes de jeu", value="`invite` : envoie le lien d'invitation du bot\n`ping` : renvoie la latence du bot\n`start` : commence une partie\n`fin` : finit une partie\n`mot` : affiche le mot en cours\n`bobo` : botus!\n`stats` : affiche vos statistiques\n`classement` : classement du serveur\n`global` : classement tous serveurs\n`support` : affiche le lien du serveur Botus\n`bug` : signaler un bug\n`suggest` : proposer un mot\n`help` : affiche cette liste", inline=False)

    await ctx.response.send_message(embed=embed, ephemeral=True)

class MessageConverter(commands.Converter):
    async def convert(self, ctx, argument):
        try:
            message = await commands.MessageConverter().convert(ctx, argument)
        except commands.BadArgument:
            raise commands.BadArgument('Message introuvable.') from None
        else:
            return message

# Envoi un message dans 1093581382581751888 quand le bot rejoint un serveur
@bot.event
async def on_guild_join(guild):
    channel = bot.get_channel(1093581382581751888)
    # (guild.invite n'existe pas : avant, ce message ne partait jamais)
    lien = "pas d'invitation (permission manquante)"
    salon = next((ch for ch in guild.text_channels if ch.permissions_for(guild.me).create_instant_invite), None)
    if salon is not None:
        try:
            lien = (await salon.create_invite(max_age=7 * 24 * 3600, unique=False, reason="Arrivée de Botus")).url
        except discord.HTTPException:
            pass
    await channel.send(f"Botus a rejoint le serveur {guild.name} ({guild.id}), contenant {guild.member_count} membres. Lien : {lien}")

@bot.event
async def on_command_error(ctx, error):
    # send message to 1092509916238979182
    if not isinstance(error, commands.CommandNotFound):
        ou = f"le serveur {ctx.guild.name} (id : {ctx.guild.id}) dans le channel #{ctx.channel.name} (id : {ctx.channel.id})" if ctx.guild else "un message privé"
        await bot.get_channel(1092509916238979182).send(f"Une erreur est survenue : {error} dans {ou}")
        raise error

# Erreurs des slash commands (avant : « L'application ne répond pas » sans explication)
@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        msg = "Tu n'as pas la permission d'utiliser cette commande."
    elif isinstance(error, app_commands.NoPrivateMessage):
        msg = "Cette commande ne marche que sur un serveur."
    else:
        msg = "Une erreur est survenue, elle a été signalée aux développeurs."
        ou = f"le serveur {interaction.guild.name} (id : {interaction.guild.id})" if interaction.guild else "un message privé"
        nom = interaction.command.name if interaction.command else "?"
        try:
            await bot.get_channel(1092509916238979182).send(f"Une erreur est survenue : {error} (commande /{nom}) dans {ou}")
        except Exception:
            pass
        traceback.print_exception(error)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass

# Regarde si la commande existe

@bot.event
async def on_message(message):
    global tries
    global guessed_letters

    #ignore lui meme
    if message.author == bot.user:
        return

    if message.author.id in blacklisted_users:
        return

    # Tickets de bug (relais MP <-> salon, $fermer)
    if await gerer_ticket(message):
        return

    if bot.user in message.mentions:
        latency = round(bot.latency * 1000)
        await message.channel.send(f"Pong! Latence: {latency}ms")

    # Faites pas attention
    if message.guild is not None and await get_quoifeur(message.guild.id) == 1:
        if 'quoi' in message.content.lower() or 'cwa' in message.content.lower() or 'kwa' in message.content.lower() or 'qwa' in message.content.lower() or 'koi' in message.content.lower() or 'koa' in message.content.lower() or 'quouwa' in message.content.lower() or 'quoua' in message.content.lower():
            roll = random.randint(0, 1000)
            if roll <= 69:
                await message.channel.send('COUBAKA :star2:')
            elif 69 < roll <= 300:
                await message.channel.send('COUBEH :star:')
            elif roll > 300:
                await message.channel.send('FEUR')

        if 'ui' in message.content.lower():
            roll = random.randint(0, 10)
            if roll <= 1:
                await message.channel.send('STITI :star2:')
            else:
                await message.channel.send('FI')
        
        if 'ok' in message.content.lower() or 'okay' in message.content.lower():
            roll = random.randint(0, 10)
            await message.channel.send('BOOMER')

        if 'ratio' in message.content.lower():
            await message.add_reaction('👍')

    await bot.process_commands(message)
    if message.author.id in DEV_ID: #admin commands :)
        # Le premier mot est la commande, le reste les arguments.
        # (Avant : comparaisons de tranches de longueur fausse, $adreset qui se
        # déclenchait aussi sur $adresetguessed, etc.)
        mots = message.content.split()
        cmd = mots[0] if mots else ""
        args = mots[1:]
        guild = message.guild

        def arg_id(i=0):
            return int(args[i]) if len(args) > i and args[i].isdigit() else None

        async def usage(texte):
            await message.channel.send(f"Usage : `{texte}`")

        async def serveur_vise(nom_cmd):
            # id du serveur en argument, sinon le serveur courant
            gid = arg_id()
            if gid is None and guild is not None:
                gid = guild.id
            if gid is None:
                await usage(f"{nom_cmd} <id du serveur>")
            return gid

        if cmd == '$adcountusers': #compte le nombre d'utilisateurs
            nb_users = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            await message.channel.send(f"Nombre d'utilisateurs : {nb_users}")

        elif cmd == '$adcountservers': #compte le nombre de serveurs
            await message.channel.send(f"Nombre de serveurs : {len(bot.guilds)}")

        elif cmd == '$adcountgames': #compte le nombre de parties
            nb = c.execute('SELECT COALESCE(SUM(parties), 0) FROM servers').fetchone()[0]
            await message.channel.send(f"Nombre de parties : {nb}")

        elif cmd == '$advotes': # votes sur discordbotlist
            try:
                r = await asyncio.to_thread(requests.get, 'https://discordbotlist.com/api/v1/bots/1086344574689095741/upvotes', timeout=10)
                await message.channel.send(f"Nombre de votes sur dbl : {len(r.json())}")
            except Exception as e:
                await message.channel.send(f"Impossible de lire les votes : {e}")

        elif cmd == '$adstats': # affiche le nombre de serveurs et d'utilisateurs
            nb = c.execute('SELECT COALESCE(SUM(parties), 0) FROM servers').fetchone()[0]
            await message.channel.send(f"Nombre de serveurs : {len(bot.guilds)}\nNombre d'utilisateurs : {len(bot.users)}\nNombres de parties totales : {nb}")

        elif cmd == '$adcreate': #crée un channel #botus si il n'yen a pas encore
            if guild is None:
                await message.channel.send("À utiliser sur un serveur.")
            elif await get_channel_id(guild.id) is None:
                await message.channel.send('Création du channel en cours...')
                channel = await guild.create_text_channel(CHANNEL_NAME)
                await channel.send('Channel créé!')
                c.execute("UPDATE servers SET channel_id=? WHERE server_id=?", (channel.id, guild.id))
                conn.commit()
            else:
                await message.channel.send('Le channel existe déjà!')

        elif cmd == '$adset': #set le channel #botus
            if guild is None:
                await message.channel.send("À utiliser sur un serveur.")
            else:
                await ensure_server(guild.id)
                c.execute("UPDATE servers SET channel_id=? WHERE server_id=?", (message.channel.id, guild.id))
                conn.commit()
                await message.channel.send('Channel défini!')

        elif cmd in ('$adrestart', '$adstop'):
            # Dans Kubernetes, le conteneur est relancé dès que le bot s'arrête :
            # les deux commandes redémarrent donc le bot. (bot.start après bot.close
            # ne marchait pas.) Arrêt durable : kubectl scale --replicas=0.
            await message.channel.send('Redémarrage en cours...')
            await bot.close()

        elif cmd == "$adgetchannelid":
            if guild is None:
                await message.channel.send("À utiliser sur un serveur.")
            else:
                await message.channel.send(str(await get_channel_id(guild.id)))

        elif cmd == '$adquoifeur' and args[:1] in (['on'], ['off']):
            if guild is None:
                await message.channel.send("À utiliser sur un serveur.")
            else:
                quoifeur = 1 if args[0] == 'on' else 0
                await ensure_server(guild.id)
                c.execute("UPDATE servers SET quoifeur=? WHERE server_id=?", (quoifeur, guild.id))
                conn.commit()
                await message.channel.send(f"Quoifeur {'activé' if quoifeur else 'désactivé'}!")

        elif cmd == '$adsay':
            texte = message.content[len(cmd):].strip()
            if texte:
                await message.channel.send(texte)
            if guild is not None:
                await message.delete()

        elif cmd == '$adstatus':
            await bot.change_presence(activity=discord.Game(name=message.content[len(cmd):].strip()))
            await message.channel.send('Status changé!')

        elif cmd == '$adaddwins': #ajoute une victoire
            if not message.mentions:
                await usage("$adaddwins @membre")
            else:
                await add_win(message.mentions[0].id)
                await message.channel.send('1 victoire ajoutée a ' + message.mentions[0].name + '!')

        elif cmd == '$admot': #montre le mot
            gid = await serveur_vise(cmd)
            if gid is not None:
                word = await get_mot(gid)
                await message.author.send('Le mot est : ' + word.upper() + ' !')
                await message.channel.send('Le mot a été envoyé en DM!')

        elif cmd in ('$adwin', '$adlose'): #gagne / perd la partie
            gid = await serveur_vise(cmd)
            if gid is not None:
                word = await get_mot(gid)
                if cmd == '$adwin':
                    await message.channel.send('Bravo, vous avez trouvé! Le mot etait bien "' + word.upper() + '" !')
                else:
                    await message.channel.send('Vous avez perdu! Le mot etait "' + word.upper() + '".')
                await new_word(gid)
                next_word = await get_mot(gid)
                await message.channel.send('Nouveau mot (' + str(len(next_word)) + ' lettres) : \n' + await game_status(gid))

        elif cmd == '$adreset': #remet le nombre d'essais a 6
            gid = await serveur_vise(cmd)
            if gid is not None:
                await resetTries(gid)
                await message.channel.send('Nombre d\'essais remis a 6!')

        elif cmd == '$adviewtries': #montre le nombre d'essais
            gid = await serveur_vise(cmd)
            if gid is not None:
                await message.channel.send('Nombre d\'essais restants: ' + str(6 - (await get_tries(gid) or 0)))

        elif cmd == '$adviewguessed': #montre les lettres essayees
            gid = await serveur_vise(cmd)
            if gid is not None:
                await message.channel.send('Lettres essayees : ' + (await get_guessed_letters(gid) or "(aucune)"))

        elif cmd == '$adresetguessed': #retire les lettres essayees
            gid = await serveur_vise(cmd)
            if gid is not None:
                await reset_guessed_letters(gid)
                await message.channel.send('Lettres essayees remises a 0!')

        elif cmd == '$adletters': #montre les lettres correctes (le mot à trouver)
            gid = await serveur_vise(cmd)
            if gid is not None:
                await message.channel.send('Lettres correctes : ' + (await get_correct_letters(gid) or "(aucune)"))

        elif cmd == '$adresetletters':
            # correct_letters contient le mot à trouver : le vider cassait la partie.
            # On le remet donc en accord avec le mot en cours (réparation).
            gid = await serveur_vise(cmd)
            if gid is not None:
                word = await get_mot(gid)
                c.execute("UPDATE servers SET correct_letters=? WHERE server_id=?", (word, gid))
                conn.commit()
                await message.channel.send('Lettres correctes remises sur le mot en cours.')

        elif cmd == '$adgetusers':
            users = await get_users(bot)
            await send_long(message.channel, f"{len(users)} utilisateurs :\n" + "\n".join(f"{uid} {nom}" for uid, nom in users))

        elif cmd == '$adgetservers':
            servers = await get_servers(bot)
            await send_long(message.channel, f"{len(servers)} serveurs :\n" + "\n".join(f"{gid} {nom}" for gid, nom in servers))

        elif cmd == '$adblacklist': #ajoute un user a la blacklist
            user_id = arg_id()
            if user_id is None:
                await usage("$adblacklist <id utilisateur>")
            else:
                blacklisted_users.add(user_id)
                c.execute("INSERT OR IGNORE INTO blacklist (user_id) VALUES (?)", (user_id,))
                conn.commit()
                await message.channel.send(f"Utilisateur {user_id} ajouté à la blacklist.")

        elif cmd == '$adunblacklist': #retire un user de la blacklist
            user_id = arg_id()
            if user_id is None:
                await usage("$adunblacklist <id utilisateur>")
            else:
                blacklisted_users.discard(user_id)
                c.execute("DELETE FROM blacklist WHERE user_id=?", (user_id,))
                conn.commit()
                await message.channel.send(f"Utilisateur {user_id} retiré de la blacklist.")

        elif cmd == '$advolaille': #active/desactive le mode volaille sur un serveur
            gid = await serveur_vise(cmd)
            if gid is not None:
                await ensure_server(gid)
                current = c.execute("SELECT volaille FROM servers WHERE server_id=?", (gid,)).fetchone()
                new_val = 0 if (current and current[0]) else 1
                c.execute("UPDATE servers SET volaille=? WHERE server_id=?", (new_val, gid))
                conn.commit()
                await message.channel.send(f"Mode volaille {'activé' if new_val else 'désactivé'} sur le serveur {gid}!")

        elif cmd == '$adjoinserver': #renvoie le lien du serveur avec l'id specifié
            cible = bot.get_guild(arg_id()) if arg_id() is not None else None
            if cible is None:
                await usage("$adjoinserver <id du serveur> (serveur où Botus est présent)")
            else:
                # premier salon où le bot a le droit de créer une invitation
                salon = next((ch for ch in cible.text_channels if ch.permissions_for(cible.me).create_instant_invite), None)
                invite = None
                if salon is not None:
                    try:
                        invite = await salon.create_invite(max_age=300, reason="Demandé par un dev de Botus")
                    except discord.HTTPException:
                        pass
                if invite is None:
                    await message.channel.send(f"Impossible de créer une invitation pour {cible.name} : permission manquante.")
                else:
                    await message.channel.send(f"Lien d'invitation pour le serveur {cible.name} (5 min) : {invite.url}")

        elif cmd == '$ticket': # ouvre un ticket pour quelqu'un (ex. ancien signalement)
            uid = arg_id()
            user = None
            if uid is not None:
                try:
                    user = bot.get_user(uid) or await bot.fetch_user(uid)
                except discord.HTTPException:
                    user = None
            if user is None:
                await usage("$ticket <id utilisateur> [contexte du signalement]")
            else:
                contexte = message.content.split(None, 2)[2].strip() if len(args) > 1 else ""
                try:
                    salon, nouveau, membre = await ouvrir_ticket(user)
                except Exception as e:
                    await message.channel.send(f"Impossible d'ouvrir le ticket : {e}")
                    return
                await envoyer(salon, f"**Ticket ouvert par {message.author.display_name} pour {user.name}** ({user.mention}, `{user.id}`)\n\n**SIGNALEMENT D'ORIGINE**\n{contexte or '(non précisé)'}", [])
                etat = "membre du serveur support, ajouté au salon" if membre else "relais par MP"
                if nouveau and not membre:
                    try:
                        await user.send(
                            "🐞 Bonjour ! Tu avais signalé un bug sur Botus"
                            + (f" : « {contexte} »" if contexte else "")
                            + ".\nLes développeurs aimeraient en savoir plus : tu peux leur répondre directement ici, en message privé (texte et images)."
                        )
                        etat += ", MP envoyé"
                    except discord.HTTPException:
                        await salon.send(f"⚠️ Impossible d'envoyer un MP à {user.name} : ses messages privés sont fermés.")
                        etat += ", **MP impossible**"
                await message.channel.send(f"Ticket {'ouvert' if nouveau else 'déjà ouvert'} pour {user.name} : {salon.mention} ({etat})")

        elif cmd == '$adhelp': #envoie en DM les commandes admins
            await message.author.send(ADHELP)
            await message.channel.send('Commandes admins secrètes envoyé en mp :ok_hand: :spy:')

    #verifie que le channel est bien botus
    if message.guild is not None and message.channel.id == await get_channel_id(message.guild.id):
        norm_content = normalize(message.content)
        if norm_content in dico_fr or norm_content in mots_fr or norm_content in mots_volaille:

            if message.content[0] == '.':
                return

            current_word = str(await get_mot(message.guild.id))
            if len(norm_content) == len(current_word) and norm_content[0] == current_word[0]: #verifie que le mot respecte les conditions
                status=""
                correct=0

                await add_tries(message.guild.id) #ajoute un essai
                mot_emote=""
                for letter in norm_content: #ajoute les lettres dans mot_emote
                    mot_emote+=":regional_indicator_"+letter+": "
                guess = norm_content
                target = normalize(str(await get_correct_letters(message.guild.id)))
                result: list[str | None] = [None] * len(guess)
                target_available = list(target)

                # passe 1 : positions exactes (rouge)
                for i in range(len(guess)):
                    if guess[i] == target_available[i]:
                        result[i] = ':red_square: '
                        target_available[i] = None
                        correct += 1

                if correct == len(target):
                    await message.channel.send('Bravo <@'+ str(message.author.id) +'>, vous avez gagné! Le mot etait bien "' + target.upper() + '" ! :tada:')
                    if not await get_secret(message.guild.id):
                        await add_win(message.author.id)
                        await add_server_win(message.guild.id)
                        await add_user_server_win(message.author.id, message.guild.id)
                    await new_word(message.guild.id)
                    await resetTries(message.guild.id)
                    next_word = await get_mot(message.guild.id)
                    await message.channel.send('Nouveau mot (' + str(len(next_word)) + ' lettres) : \n' + await game_status(message.guild.id))
                    return

                # passe 2 : lettres présentes mais mal placées (jaune), limitées aux occurrences restantes
                for i in range(len(guess)):
                    if result[i] is not None:
                        continue
                    if guess[i] in target_available:
                        result[i] = ':yellow_square: '
                        target_available[target_available.index(guess[i])] = None
                    else:
                        result[i] = ':black_large_square: '

                status = ''.join(r for r in result if r is not None)
                if await get_tries(message.guild.id)>5:
                    await message.channel.send('Vous avez perdu! Le mot etait "' + target.upper() + '".')
                    if not await get_secret(message.guild.id):
                        await add_lose(message.author.id)
                    await new_word(message.guild.id)
                    await resetTries(message.guild.id)
                    next_word = await get_mot(message.guild.id)
                    await message.channel.send('Nouveau mot (' + str(len(next_word)) + ' lettres) : \n' + await game_status(message.guild.id))
                    return
                else:
                    await message.channel.send(mot_emote + "\n" + status + "\n" + str(6-await get_tries(message.guild.id))+'/6 essais restants')

bot.run(TOKEN) #run bot