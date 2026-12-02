# Brancher la discussion et l'assistant d'appel dans l'app

Toutes les réponses viennent de nos données (médaillon). Le code calcule, l'IA rédige, les contrôles vérifient.
Les exemples ci-dessous sont de vraies réponses (Florame × lavande, modèle qwen2.5:7b, 2/12/2026).
Détail des champs : `docs/contrat_api.md` (v0.7.0) et `/docs` (Swagger).

## 0. Avant tout : le modèle tourne-t-il ?

`GET /discussion/disponible` → `{"disponible": true, "modele": "qwen2.5:7b", "detail": ""}`

`disponible: false` : cacher (ou griser) tous les boutons IA ci-dessous. Le reste de l'app marche comme avant.

Pour que ce soit `true` : Ollama ouvert sur la machine, et l'API qui le voit.
En Docker : `OLLAMA_URL=http://host.docker.internal:11434` dans le `compose.yaml` (service de l'API).
Sur Railway, il n'y a pas d'Ollama : `disponible` vaut `false` et les routes ci-dessous répondent `503`.

## 1. Sur la fiche client : les 4 boutons

Corps commun : `{"evenement_id": "EVT-003", "compte_id": "CPT-001"}`

### Préparer mon appel — `POST /assistant/preparer`

Réponse (extrait) :
```json
{"nom_compte": "Florame",
 "etapes": [
  {"etape": "Accroche", "texte": "Bonjour, je vous appelle suite au brief que nous avons échangé pour votre gamme visage bio du 21/10.", "origine": "ia_non_relue"},
  {"etape": "Le fait", "texte": "Votre Eau Florale de Lavande Bio contient de la lavande, un ingrédient visé. 80 de vos 231 produits analysés sont en exposition probable. Source : …", "origine": "relu"},
  {"etape": "La question", "texte": "Souhaitez-vous sécuriser l'origine de la lavande de vos produits pour vos prochains lancements ?", "origine": "relu"},
  {"etape": "Si le client hésite (1)", "texte": "Doit-on prévoir une alternative à la lavande pour vos prochains lancements ?", "origine": "relu"},
  {"etape": "Si le client hésite (2)", "texte": "…", "origine": "relu"},
  {"etape": "Prochaine étape", "texte": "Pouvons-nous discuter ensemble des actions à mettre en place pour sécuriser l'origine de la lavande dans vos produits ?", "origine": "ia_non_relue"}],
 "source_nom": "Sénat, question écrite n° 04988 …", "source_url": "https://www.senat.fr/…"}
```
Afficher les étapes dans l'ordre. Badge selon `origine` : `relu` (vert), `ia_non_relue` (orange « non relue »), `code` (rien).

### Modifier la phrase — `POST /assistant/ajuster`

Corps : `+ {"texte": "<la phrase affichée>", "consigne": "plus_court"}`
(`plus_court`, `plus_direct`, `plus_doux`, ou `libre` avec `"precision": "Mentionne le brief gamme visage bio"`)

Réponse : `{"texte": "80 de vos 231 produits sont en exposition probable, dont votre Eau Florale de Lavande Bio. Source : …", "statut": "non_relue", …}`

`statut: refusee` : `texte` est la phrase d'origine, inchangée ; afficher « Pas de meilleure version, la phrase reste telle quelle ».
Boutons : « Utiliser » (remplace la phrase affichée) / « Annuler ».

### Poser une question — `POST /discussion`

Corps : `+ {"question": "Quels produits je cite ?", "historique": [{"question": "…", "reponse": "…"}]}` (3 derniers échanges au plus, 300 caractères par question)

Réponse : `{"reponse": "80 des 231 produits de Florame sont en exposition probable. À citer en premier : Eau Florale de Lavande Bio, Composition Relax et …", "statut": "donnees", "faits_utilises": [...], "source_nom": "…"}`

| `statut` | Qui a répondu | Afficher |
|---|---|---|
| `donnees` | le code, depuis nos données (questions courantes : pourquoi ce client, produits, source, relances, que proposer…) | « tiré de nos données » + source |
| `non_relue` | l'IA (questions libres) | badge « non relue » + source |
| `refusee` | les contrôles ont refusé l'IA ; `reponse` = « Je n'ai pas cette information dans nos données. » | style neutre, sans badge |
| `code` | salutation (« hello », « help ») | rien |

Attente : jusqu'à 15 s pour une réponse de l'IA (instantané pour `donnees`). Bloquer « Envoyer » pendant l'attente.

### Après l'appel — `POST /assistant/compte-rendu`

Corps : `+ {"notes": "ok lavande FR pr gamme visage, inquiet dispo, veut une propale avant le salon"}`

Réponse : `{"compte_rendu": "Le client accepte l'utilisation de la lavande française pour la gamme visage bio. Il est inquiet concernant la disponibilité et souhaite recevoir une proposition tarifaire avant le salon.", "prochaine_action": "Envoyer une proposition tarifaire au client.", "ecrit_dans_crm": false, …}`

Rien n'est écrit dans Pegasus : bouton « Copier ».

## 2. À l'accueil : Saisir un sujet — `POST /discussion/sujet`

Corps : `{"texte": "La récolte de rose de Damas en Bulgarie a été divisée par deux en 2025."}`

Réponse :
```json
{"statut": "trouve",
 "compris": "Compris : vous voulez suivre la récolte de rose de Damas en Bulgarie qui a été divisée par deux en 2025.",
 "evenements": [
   {"evenement_id": "EVT-006", "titre": "Rose de Damas : la récolte bulgare divisée par deux", "nb_produits": 33, "nb_clients": 5, …},
   {"evenement_id": "EVT-004", "titre": "Rose : la récolte bulgare divisée par deux", "nb_produits": 56, "nb_clients": 5, …}]}
```
Afficher `compris`, puis un bouton par événement (titre + `nb_produits` + `nb_clients`). Au clic : ouvrir l'événement
(`/evenements/{id}/appels`) ; la discussion continue avec `POST /discussion` sur cet `evenement_id`.

`statut: inconnu` (ex. « Le prix de la vanille explose ») : afficher `reponse`, sans bouton.

## 3. Erreurs

`404` compte absent de la liste d'appels de l'événement · `422` champ manquant ou trop long · `503` aucun modèle (cacher les boutons).
