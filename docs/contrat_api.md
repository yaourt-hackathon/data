# Contrat d'API — version 0.7.0

Équipe 7 Yaourt · dépôt `data` · branche `develop` (et `main` après fusion).

**Règle de livraison** : on ajoute des routes et des champs, on ne renomme ni ne retire rien.
L'application génère son client à partir de `/openapi.json` : une route renommée casse sa compilation.
Tout changement qui romprait cette règle passe par une version majeure annoncée à l'avance.

Documentation vivante : `http://127.0.0.1:8000/docs`

## Les routes

| Route | Ce qu'elle renvoie | Depuis |
|---|---|---|
| `GET /health` | L'API répond, les données sont présentes | v0.1 |
| `GET /marques` | Les marques et leur urgence (EVT-001) | v0.2 |
| `GET /exposition?marque=` | Le détail d'une marque (EVT-001) | v0.2 |
| `GET /evenements` | La liste des événements calculés | v0.4 |
| `GET /evenements/{evenement_id}/appels` | La liste d'appels classée : clients, puis prospects | v0.4 |
| `GET /comptes/{compte_id}` | Un compte, ses marques, les événements qui le touchent, les produits concernés | v0.4 |
| `GET /evenements/{evenement_id}/textes` | Le « Compris : … » de l'IA et les phrases prévues sur cet événement | **v0.6** |
| `GET /echanges?evenement_id=&type_texte=&entree=` | La réponse de l'IA à Corriger, Saisir un sujet, question de précision | **v0.6** |
| `GET /discussion/disponible` | Le modèle de la discussion tourne-t-il ? | **v0.7** |
| `POST /discussion` | Une question libre du commercial, réponse du LLM en direct, non relue (prototype, hors démo) | **v0.7** |
| `POST /discussion/sujet` | « Saisir un sujet » en direct : les événements trouvés et le « Compris » de l'IA (prototype, hors démo) | **v0.7** |
| `POST /assistant/preparer` | Le déroulé de l'appel d'un client (prototype, hors démo) | **v0.7** |
| `POST /assistant/ajuster` | Ré-écrire une phrase : plus court, plus direct, plus doux, libre (prototype) | **v0.7** |
| `POST /assistant/compte-rendu` | Après l'appel : notes → compte rendu et prochaine action (prototype) | **v0.7** |

Erreurs : `404` si l'événement ou le compte n'existe pas, `503` si les données ne sont pas calculées (ou, pour `/discussion`, si aucun modèle ne tourne).

## GET /evenements/{evenement_id}/appels

Exemple de réponse. Les valeurs montrent la forme, ce ne sont pas des résultats.

```json
{
  "date_maj": "2026-11-12",
  "crm_fictif": true,
  "evenement": {
    "evenement_id": "EVT-001",
    "type": "reglementation",
    "titre": "Nouveaux allergènes de parfum à étiqueter",
    "resume": "…",
    "source_nom": "Règlement (UE) 2023/1545",
    "source_url": "https://eur-lex.europa.eu/eli/reg/2023/1545/oj",
    "date_publication": "2023-07-27",
    "date_echeance": "2028-07-31",
    "statut_validation": "valide",
    "nb_comptes_a_appeler": 4
  },
  "clients": [
    {
      "rang": 1,
      "compte_id": "CPT-001",
      "nom_compte": "Florame",
      "statut": "client",
      "score": 50,
      "raison_classement": "5 produits sur 6 en exposition probable (83 %).",
      "fait": "5 de vos 6 produits analysés sont en exposition probable…",
      "question": "Pour ces produits, préférez-vous compléter l'étiquette ou revoir le parfum ?",
      "arguments": "",
      "origine_textes": "llm_valide",
      "nb_produits_analyses": 6,
      "nb_probable": 5,
      "nb_possible": 0,
      "part_probable": 0.83,
      "confiance": "faible"
    }
  ],
  "prospects": []
}
```

### Champs à connaître côté application

| Champ | À quoi il sert à l'écran |
|---|---|
| `groupe clients` / `prospects` | Deux listes séparées, chacune classée de 1 à N. Ne pas les fusionner |
| `rang` | L'ordre d'appel dans son groupe |
| `score` | `5 × probable (10 max) + 2 × possible (10 max) + 30 × part de probable`. Calculé par du code lisible, pas par un modèle |
| `fait`, `question` | À afficher tels quels. Ne rien reformuler côté application |
| `origine_textes` | `gabarit` : phrase écrite par le code. `llm_valide` : écrite par le LLM local et relue par une personne. Concerne le champ `fait` |
| `arguments` | Vide tant qu'aucun argument n'est validé. Prévoir que le bloc puisse ne pas s'afficher |
| `relances` | v0.6 · 2 questions pour relancer l'échange, écrites par l'IA et relues. Liste vide si rien n'est validé |
| `pourquoi_client` | v0.6 · Pourquoi appeler ce client aujourd'hui (relation et chiffres). Vide si rien n'est validé |
| `modele_textes`, `date_textes` | v0.5 · Le modèle local qui a écrit le texte et la date |
| `confiance` | `faible` sous 10 produits analysés, `bonne` à partir de 20. À montrer : le classement est fragile sur peu de produits |
| `crm_fictif` | Toujours vrai. L'écran doit porter une mention « données de démonstration » |

## GET /comptes/{compte_id}

Renvoie le compte, ses marques, ses chiffres de ventes fictifs (`classe_ca`, `nb_parfums`,
`quantite_kg_annee`) et, pour chaque événement qui le touche, la liste des produits concernés
avec leurs ingrédients repérés.

C'est l'écran « avant le rendez-vous » : tout s'y trouve sans rappeler `/evenements`.
Chaque bloc d'événement porte, en plus du `fait` et de la `question` :

| Champ | À quoi il sert |
|---|---|
| `source_nom`, `source_url` | Ouvrir la source du fait depuis la fiche |
| `date_echeance` | Vide s'il n'y en a pas |
| `nb_probable`, `nb_possible` | Afficher « 5 sur 6 » sans recompter la liste de produits |
| `confiance` | Le classement est fragile sous 10 produits analysés |
| `origine_textes` | `gabarit` ou `llm_valide`, comme dans la liste d'appels |

Chaque produit porte `reference_parfum` : la référence fictive du parfum vendu pour ce produit,
vide si on n'en vend pas. C'est ce qui relie le produit du client à ce que Givaudan lui fournit.

Depuis v0.6, la fiche porte aussi `potentiel` (A, B ou C, pour un prospect) et `objet_dernier_contact`, tous deux fictifs.

## GET /evenements

La liste des événements calculés, avec pour chacun le nombre de comptes à appeler.
Un événement n'apparaît que s'il est marqué `valide` ou `test` par une personne, et s'il a au moins une règle.

| Événement | Source | `a_l_accueil` |
|---|---|---|
| EVT-001 · Nouveaux allergènes de parfum à étiqueter | Règlement (UE) 2023/1545 | oui |
| EVT-003 · Lavande : la filière française en crise | Sénat, question écrite n° 04988 (04/12/2025) | oui |
| EVT-004 · Rose : la récolte bulgare divisée par deux | BNR, radio nationale bulgare (28/01/2026) | oui |
| EVT-005 · Lavande fine | même source qu'EVT-003, recherche resserrée | non : ouvert par « Corriger » |
| EVT-006 · Rose de Damas | même source qu'EVT-004, recherche resserrée | non : ouvert par la question de précision |

`a_l_accueil` (v0.6) : faux pour un événement qu'on n'atteint que par un échange avec l'IA. L'accueil ne montre que les autres.
`EVT-002` (essai bergamote) est `a_valider` : il n'est pas servi.

## GET /evenements/{evenement_id}/textes (v0.6)

La reformulation de l'événement, écrite à l'avance par le LLM local et relue :
`compris` (« Compris : on cherche… »), `accroche`, `ce_qui_change` (toujours le résumé du jour de la source),
`pourquoi_maintenant`, `a_verifier` et `ingredients` (les noms INCI vraiment cherchés).
`origine_textes` vaut `aucun` tant que rien n'est relu : l'app garde alors son propre texte.
`phrases_prevues` liste ce que le commercial peut taper sur cet événement.

## GET /echanges (v0.6)

La réponse à une phrase du commercial. Paramètres : `evenement_id`, `type_texte`
(`correction`, `evenement` ou `question_precision`) et `entree` (la phrase ; majuscules, espaces et point final ne comptent pas).

| Bouton | Phrase prévue | Réponse |
|---|---|---|
| Corriger (EVT-003) | « Regarde seulement la lavande fine, pas le lavandin. » | `compris`, `ce_qui_change` (98 → 50 produits), `evenement_cible` = EVT-005 |
| Saisir un sujet (EVT-004) | « La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025. » | `titre`, `resume` |
| Question de précision (EVT-004) | la même phrase | `question` et `reponses` : « Seulement la rose de Damas » → EVT-006, « Toutes les roses » → EVT-004 |

Une phrase non prévue renvoie `404` avec `phrases_prevues`. Rien n'est généré pendant la démo.
Un texte dont les chiffres ne sont plus ceux du jour (une règle a changé depuis la relecture) n'est pas servi.

## POST /discussion (v0.7, prototype)

Pas utilisée par la démo. Corps :

```json
{"evenement_id": "EVT-003", "compte_id": "CPT-001", "question": "Pourquoi Florame est en tête ?",
 "historique": [{"question": "…", "reponse": "…"}]}
```

`compte_id` vide : on parle de l'événement pour tous les clients. `historique` : 3 échanges au plus. `question` : 300 caractères au plus.

Réponse : `reponse`, `statut` (`non_relue`, ou `refusee` si les contrôles ont refusé la réponse du modèle),
`faits_utilises` (les lignes de faits citées), `source_nom`, `source_url`, `modele`, `avertissement`, et `motif` (pour l'équipe, pas pour l'écran).
Quand le modèle n'a pas la réponse ou qu'elle est refusée, `reponse` vaut « Je n'ai pas cette information dans nos données. »

Côté application : afficher `avertissement` (badge « non relue ») et la source sous chaque réponse ;
appeler `GET /discussion/disponible` (`disponible`, `modele`, `detail`) pour afficher ou cacher le champ. Sans Ollama, `POST /discussion` répond `503`.

## POST /discussion/sujet (v0.7, prototype)

Corps : `{"texte": "La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025."}` (300 caractères au plus).

Réponse : `statut` (`trouve` ou `inconnu`), `reponse` (« Compris : … »), `evenements` (le plus précis d'abord : `evenement_id`, `titre`,
`nb_produits`, `nb_clients`, `source_nom`, `source_url`), `modele`, `motif`, `avertissement`.

Côté application : afficher `reponse`, puis un bouton par événement ; au clic, la discussion continue avec `POST /discussion`
sur cet `evenement_id`. `inconnu` : afficher `reponse` (« pas encore dans nos données »), sans bouton.
Le code choisit les événements ; le modèle n'écrit que la phrase. Si sa phrase ne passe pas les contrôles, le code l'écrit lui-même.

## Assistant d'appel : POST /assistant/* (v0.7, prototype)

Corps commun : `{"evenement_id": "EVT-003", "compte_id": "CPT-001"}`.

- `/assistant/preparer` → `etapes` : liste de `{etape, texte, origine}` (Accroche, Le fait, La question, Si le client hésite (1 et 2), Prochaine étape).
- `/assistant/ajuster` + `texte`, `consigne` (`plus_court`, `plus_direct`, `plus_doux`, `libre`) et `precision` (avec `libre`)
  → `texte` (nouvelle phrase, ou l'origine si refusée), `statut` (`non_relue` / `refusee`), `motif`.
- `/assistant/compte-rendu` + `notes` → `compte_rendu`, `prochaine_action`, `origine`, `ecrit_dans_crm` (toujours faux).

`origine` vaut `relu` (écrit avant et relu), `ia_non_relue` (écrit en direct) ou `code` (la phrase de l'IA a été refusée par les contrôles).
Côté application : afficher un badge « non relue » sur ce qui est `ia_non_relue`, et un bouton Copier sur chaque texte.
Erreurs : `404` compte absent de la liste d'appels, `422` consigne libre sans précision, `503` aucun modèle.

## Vocabulaire

On écrit **exposition probable**, jamais « non conforme ». Le règlement impose un étiquetage
au-delà d'un seuil, et nous ne connaissons pas les concentrations. Un contrôle du pipeline
refuse tout texte contenant « non conforme », « illégal » ou « interdit ».

Les comptes, leur statut client ou prospect, les commerciaux (`KAM-01`…) et les ventes sont
**fictifs** et marqués comme tels. Aucun nom de personne.

Ils s'inspirent de **Pegasus**, le CRM des commerciaux de Givaudan, et de l'ERP pour les ventes.
**Atlas**, le suivi des projets techniques relié à Pegasus, est la source naturelle d'une version
ultérieure : il porte l'avancement des projets côté technique.

## Récupérer le client

```bash
npm run api:pull     # côté hackathon-app, après chaque nouvelle version annoncée
```

Les livraisons sont annoncées dans le canal de l'équipe avec le numéro d'étiquette.
