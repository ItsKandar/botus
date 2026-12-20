"""Génère bot/mots/mots.py (mots à deviner) à partir de Lexique 3.83.

Lexique (http://www.lexique.org, licence CC BY-SA 4.0) n'est pas dans le dépôt :
    curl -LO http://www.lexique.org/databases/Lexique383/Lexique383.tsv
    python3 outils/generer_mots.py Lexique383.tsv

Critères : lemmes (noms, adjectifs, verbes à l'infinitif, adverbes), de 5 à 10
lettres, lettres seules (pas de trait d'union ni d'apostrophe), fréquence d'au
moins SEUIL occurrences par million (films ou livres), présents dans dico_fr,
hors outils/exclus.txt. Les accents sont retirés, comme normalize() du bot.
"""
import csv
import re
import sys
import unicodedata
from pathlib import Path

SEUIL = 3.0
CATEGORIES = {"NOM", "ADJ", "VER", "ADV"}
RACINE = Path(__file__).resolve().parent.parent


def normalize(mot):
    mot = unicodedata.normalize("NFD", mot.lower())
    mot = "".join(c for c in mot if unicodedata.category(c) != "Mn")
    return mot.replace("œ", "oe").replace("æ", "ae")


def charger_dico():
    ns = {}
    exec((RACINE / "bot/mots/dico.py").read_text(encoding="utf-8"), ns)
    return set(ns["dico_fr"])


def charger_exclus():
    lignes = (RACINE / "outils/exclus.txt").read_text(encoding="utf-8").splitlines()
    return {l.strip() for l in lignes if l.strip() and not l.startswith("#")}


def main(chemin_lexique):
    dico, exclus = charger_dico(), charger_exclus()
    mots = set()
    with open(chemin_lexique, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["islem"] != "1" or r["cgram"] not in CATEGORIES:
                continue
            if not re.fullmatch(r"[a-zàâäçéèêëîïôöùûüÿœæ]+", r["ortho"]):
                continue
            freq = max(float(r["freqlemfilms2"] or 0), float(r["freqlemlivres"] or 0))
            mot = normalize(r["ortho"])
            if freq >= SEUIL and 5 <= len(mot) <= 10 and mot in dico and mot not in exclus:
                mots.add(mot)
    sortie = RACINE / "bot/mots/mots.py"
    with open(sortie, "w", encoding="utf-8") as f:
        f.write("# Généré par outils/generer_mots.py à partir de Lexique 3.83 (CC BY-SA 4.0).\n")
        f.write("mots_fr = [\n")
        f.writelines(f'"{m}",\n' for m in sorted(mots))
        f.write("]\n")
    print(f"{len(mots)} mots écrits dans {sortie.relative_to(RACINE)}")


if __name__ == "__main__":
    main(sys.argv[1])
