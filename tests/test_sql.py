"""Le SQL de sql/ doit redonner exactement les chiffres du pipeline pandas."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

RACINE = Path(__file__).resolve().parents[1]
MART = RACINE / "data/04_mart/mrt_liste_appels.csv"


def requete(nom):
    # les fichiers .sql gardent des chemins relatifs (lisibles) : on les ancre à la racine du repo
    texte = (RACINE / "sql" / nom).read_text().replace("'data/", f"'{RACINE}/data/")
    return duckdb.sql(texte).df()


@pytest.fixture(scope="module")
def mart():
    return pd.read_csv(MART, dtype={"compte_id": str})


def test_probables_par_compte_comme_pandas(mart):
    sql = requete("01_probables_par_compte.sql")
    attendu = mart[mart["nb_probable"] > 0].set_index(["evenement_id", "compte_id"])["nb_probable"]
    obtenu = sql.set_index(["evenement_id", "compte_id"])["nb_probable"].astype(int)
    assert obtenu.sort_index().to_dict() == attendu.sort_index().to_dict()


def test_classement_comme_pandas(mart):
    sql = requete("02_classement.sql")
    m = mart.merge(sql, on=["evenement_id", "groupe_appel", "compte_id"], suffixes=("", "_sql"))
    assert len(m) == len(mart)
    assert (m["rang"] == m["rang_sql"]).all()


def test_rejets_par_motif_font_100_pct():
    sql = requete("03_rejets_par_motif.sql")
    assert abs(sql["pct"].sum() - 100) < 0.5