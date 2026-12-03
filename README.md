# data · équipe 7 Yaourt

D'un événement (une règle qui change, un prix qui monte) à une liste d'appels de clients et de prospects,
avec pour chacun un fait sourcé et une question à poser.

Le code croise et classe. Le LLM local rédige. Le commercial valide.
On écrit « exposition probable », jamais « non conforme ».

## Lancer

Prérequis : Python 3.12 (3.13 fonctionne aussi), et pour régénérer les textes de l'IA seulement,
[Ollama](https://ollama.com) avec `qwen2.5:7b` (et `llama3.2:3b` en secours). L'API et la pipeline n'en ont pas besoin (sauf la discussion en direct, hors démo).
Aucun secret n'est nécessaire : `.env.example` liste les variables, toutes facultatives.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows : .venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt

python pipeline.py                   # recalcule tout, finit par « Contrôles : OK »
python pipeline.py --collecte        # refait d'abord la collecte publique (2 minutes, internet)
python -m pytest -q                  # les tests
uvicorn src.api:app --reload         # l'API, documentation sur http://127.0.0.1:8000/docs
```

L'API en conteneur, comme la lance le `compose.yaml` de l'application :

```bash
docker build -t data-api .
docker run --rm -p 8000:8000 data-api   # lit data/03_gold et data/04_mart tels que versionnés
```

## La chaîne

```
data/00_sources   ce qu'on reçoit ou qu'on écrit à la main. Jamais modifié par le code.
data/01_bronze    la copie brute, datée
data/02_silver    nettoyé et contrôlé. Ce qui est écarté part dans un fichier _rejets, avec la raison.
data/03_gold      ce que les règles calculent
data/04_mart      ce que l'API lit
```

| Étape | Script | Lit | Écrit |
|---|---|---|---|
| Collecte publique | `src/collecte.py` | Open Beauty Facts | `01_bronze/produits/brz_msd_produits_obf_AAAAMMJJ.csv` |
| Ingestion des fichiers reçus | `src/ingestion.py` + `regles/*.json` | `00_sources/<source>/` | bronze, et silver pour les produits |
| Nettoyage | `src/nettoyage.py` | dernier bronze produits | `02_silver/produits/slv_msd_produits.csv` et rejets |
| Événements et règles | `src/evenements.py` | `00_sources/evenements/`, `00_sources/regles_detection/` | `03_gold/gld_dim_evenements.csv` |
| Détection | `src/detection.py` | produits x règles | `03_gold/gld_fct_impact_produit.csv` |
| Comptes et ventes (fictifs) | `src/comptes.py` | `00_sources/crm/`, `00_sources/sap/` | `03_gold/gld_dim_comptes.csv` |
| Liste d'appels | `src/appels.py` | impact x comptes | `04_mart/mrt_liste_appels.csv`, `04_mart/mrt_fiche_compte.csv` |
| Contrôles | `src/controles.py` | tout | arrête le pipeline à la première erreur |

`pipeline.py` enchaîne tout dans cet ordre.

## Ce qu'on modifie à la main

| Pour | Fichier |
|---|---|
| ajouter un événement | `data/00_sources/evenements/evenements.csv` (statut `a_valider`, puis `valide` ou `test`) |
| écrire sa règle | `data/00_sources/regles_detection/EVT-00N.csv` (`role` : `direct` ou `indice`) |
| ajouter un compte ou une marque | `data/00_sources/crm/` |
| brancher une nouvelle source de scrap | `regles/<source>.json` |

Un événement n'est calculé que s'il est marqué `valide` (ou `test` pour un essai).
`EVT-002` est un événement d'essai inventé par l'équipe : il sert à vérifier que la chaîne accepte plusieurs événements.

## Données fictives, et les systèmes réels dont elles s'inspirent

Les comptes, leur statut client ou prospect, les commerciaux (`KAM-01`…) et les ventes sont inventés
pour la démonstration et marqués `fictif`. Ils ne disent rien de la relation réelle entre ces marques et Givaudan.
Aucun nom de personne, nulle part.

Chez Givaudan, ces données vivent dans deux systèmes : **Pegasus**, le CRM des commerciaux
(qualification et suivi des projets), et **Atlas**, le suivi des projets et des tâches des équipes
techniques, relié à Pegasus. Les ventes viennent de l'ERP.

| Ce qu'on a inventé | Ce que ça remplace |
|---|---|
| `00_sources/crm/comptes_fictifs.csv` | un export de comptes depuis Pegasus |
| `00_sources/crm/marques_comptes_fictif.csv` | le rattachement des marques aux comptes, dans Pegasus |
| `00_sources/sap/ventes_fictives.csv` | un export de ventes depuis l'ERP |

Brancher les vrais systèmes ne demande pas de réécrire la chaîne : on dépose l'export dans
`00_sources/`, on écrit une règle d'ingestion dans `regles/`, et le reste ne bouge pas.
Les colonnes attendues sont décrites dans ce README et dans `docs/contrat_api.md`.

## Documentation

`docs/contrat_api.md` : les routes, les champs et ce qu'ils veulent dire côté application (v0.7.0).
`docs/assistant_pour_app.md` : brancher la discussion et l'assistant d'appel dans l'app, bouton par bouton.
`docs/adr/` : les décisions d'architecture (textes de l'IA pré-calculés et relus).
`docs/benchmark_llm.pdf` : la comparaison des modèles locaux (la version qui fait foi est à la racine du fork `example-rag`).

## API (v0.7.0)

`/health`, `/marques`, `/exposition?marque=` (inchangées), `/evenements`, `/evenements/{evenement_id}/appels`,
`/comptes/{compte_id}`. On ajoute, on ne renomme ni ne retire rien : l'application génère son client à partir de `/openapi.json`.

L'API affiche les textes du LLM marqués `valide` dans `data/03_gold/gld_fct_textes_ia.csv`,
et garde le gabarit écrit par le code pour les autres (champ `origine_textes`).

Ajouts de la v0.6.0 :
- `relances` (2 questions) et `pourquoi_client` dans chaque appel et dans la fiche compte (vides tant que rien n'est relu) ;
- `potentiel` et `objet_dernier_contact` dans la fiche compte ;
- `a_l_accueil` dans chaque événement : faux pour un événement qu'on n'ouvre qu'en répondant (Corriger, question de précision) ;
- `/evenements/{evenement_id}/textes` : la reformulation « Compris : … » et les phrases prévues sur cet événement ;
- `/echanges?evenement_id=&type_texte=&entree=` : la réponse à une phrase prévue (`correction`, `evenement`,
  `question_precision`). Majuscules, espaces et point final ne comptent pas. Une phrase non prévue renvoie 404
  avec la liste des phrases prévues. Rien n'est généré pendant la démo : tout est écrit à l'avance et relu.

Ajouts de la v0.7.0 (prototype, hors démo) :
- `POST /discussion` : une question libre sur un client ou un événement, réponse du LLM en direct (voir plus bas) ;
- `GET /discussion/disponible` : le modèle tourne-t-il ? Sans Ollama (Docker seul), `POST /discussion` répond 503.
- `POST /discussion/sujet` : « Saisir un sujet » en direct ; le code trouve les événements qui le couvrent, l'IA écrit le « Compris ».
- `POST /assistant/preparer`, `/assistant/ajuster`, `/assistant/compte-rendu` : l'assistant d'appel sur la fiche client (voir plus bas).

## Textes du LLM local

```bash
ollama pull qwen2.5:7b                  # une seule fois (llama3.2:3b en secours : --modele llama3.2:3b)
python src/textes_ia.py --limite 2      # essayer sur deux comptes
python src/textes_ia.py                 # tout ce qui manque
python src/textes_ia.py --refaire-anciens   # nouvelle consigne : refait aussi les textes déjà relus
python src/textes_ia.py --relire --rang-max 2   # relecture : o = valide, n = rejete ; les 2 premiers clients d'abord
python src/evenements_ia.py             # reformulations et échanges prévus (data/00_sources/echanges/)
python src/evenements_ia.py --relire    # relecture : o = valide, n = rejete
```

Pour un client, `textes_ia.py` écrit le fait, la question, 2 relances et « pourquoi ce client » ;
pour un prospect, le fait et la question (l'app ne montre que les clients).

Le LLM reçoit des faits déjà calculés et les met en phrases. Chaque texte passe trois contrôles :
aucun chiffre absent des faits, pas de « non conforme », « illégal » ni « interdit », moins de 450 caractères ; les relances doivent être 2 questions.
Un texte refusé n'est pas enregistré : le gabarit reste.

Ce script n'est pas dans `pipeline.py` : le LLM tourne en local, par lot, quand on le décide.
Après génération, chaque ligne est à `a_relire`. Une personne met `valide` ou `rejete` et ses initiales
dans `relu_par`. Une ligne déjà décidée n'est jamais réécrite.

## Discussion en direct (prototype, hors démo)

Le commercial pose une question libre ; le code construit les faits à partir du médaillon (gold + mart),
le LLM répond seulement avec eux, les mêmes contrôles filtrent la réponse. Rien n'est relu : chaque réponse est marquée « non relue ».
Si le modèle n'a pas la réponse, ou si sa réponse ne passe pas les contrôles : « Je n'ai pas cette information dans nos données. »

```bash
python src/discuter.py --evenement EVT-003 --compte CPT-001   # un client sur un événement
python src/discuter.py --evenement EVT-003                     # l'événement : quels clients appeler…
python src/discuter.py --evenement EVT-003 --details           # montre le motif quand une réponse est refusée
python src/discuter.py --sujet "La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025."

# la même chose par l'API, avec l'API en Docker et Ollama sur le Mac
docker run --rm -p 8000:8000 -e OLLAMA_URL=http://host.docker.internal:11434 data-api
```

Contrôles en plus de ceux des textes : une obligation n'est acceptée que si elle est dans la source,
une réponse de moins de 6 mots est refusée (il faut la justifier). Chaque échange est noté dans `data/journal/discussions.csv`
(jamais versionné) pour revoir ce qui est refusé. Ne pas y taper de données personnelles.

Saisir un sujet : le code cherche les événements dont un ingrédient (ou un mot du titre) est dans le sujet tapé ; un événement précis (lavande, rose) passe avant l'événement large (allergènes). S'il y en a plusieurs, l'IA demande lequel. Un sujet absent de nos données (« vanille ») n'est pas inventé : il faut d'abord une règle vérifiée.

Limite connue : un chiffre est accepté s'il existe dans les faits, pas forcément au bon endroit.
La démo n'utilise pas cette discussion : elle n'affiche que des textes écrits à l'avance et relus.

## Assistant d'appel (prototype, hors démo)

La fiche client devient l'endroit où le commercial prépare son appel. L'IA n'intervient que pour rédiger ;
les chiffres, la détection et le classement restent au code.

```bash
python src/assistant.py preparer EVT-003 CPT-001                         # le déroulé : accroche, fait, question, relances, prochaine étape
python src/assistant.py ajuster EVT-003 CPT-001 --consigne plus_direct    # ou plus_court, plus_doux, libre --precision "…"
python src/assistant.py compte-rendu EVT-003 CPT-001 --notes "ok lavande FR, veut une propale"
```

- Préparer : le fait, la question et les relances déjà relus sont repris tels quels ; l'IA écrit seulement l'accroche et la prochaine étape.
- Ajuster : les chiffres doivent rester, la source est remise telle quelle à la fin ; sinon on rend la phrase d'origine.
- Compte rendu : seulement ce que disent les notes, pas de date inventée ; rien n'est écrit dans le CRM.
- Chaque texte porte son origine : `relu`, `ia_non_relue`, ou `code` quand la phrase de l'IA a été refusée.

## Automatisation

`.github/workflows/pipeline.yml` relance `pipeline.py` et les tests quand une source, une règle ou un script
arrive sur `develop`, et chaque nuit avec une nouvelle collecte. Si tout passe, les données recalculées sont
enregistrées sur `develop`. Sinon rien n'est publié.

## Règles d'équipe

Une tâche, une issue, une branche qui part de `develop`, une demande de fusion. Jamais `git add .`.
Seule Judicha modifie `src/`. Les autres annulent les fichiers recalculés avant d'enregistrer :
`git restore data/01_bronze data/02_silver data/03_gold data/04_mart`.

`main` est la prod : seul Oomaxime y merge `develop`, en merge commit, et ce merge redéploie l'API sur Railway
(`.github/workflows/production.yml`). La demande de fusion d'une tâche vise `develop`, jamais `main`.

`src/exposition.py` et `src/ref_allergenes.py` sont les scripts de la première version. `detection.py` et
`regles_detection/EVT-001.csv` les remplacent ; ils restent là le temps de vérifier, puis seront retirés.
