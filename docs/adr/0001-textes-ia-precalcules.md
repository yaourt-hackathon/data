# ADR 0001 · Les textes de l'IA sont écrits à l'avance et relus

Statut : accepté · 1er décembre 2026 · Judicha

## Contexte
Pour chaque appel, Amorce donne un fait sur les produits du client et une question pour ouvrir. On veut qu'un LLM les écrive, mais un commercial ne doit jamais lire un chiffre inventé. La démo tourne sur Railway, sans GPU, et le budget est de zéro.

## Options
1. LLM appelé en direct par l'API : pas de GPU sur Railway, réponse lente, rien n'est relu avant affichage.
2. API d'IA payante : pas de budget, et les données partiraient chez un tiers.
3. Tunnel vers un ordinateur de l'équipe : la démo dépend d'un Mac allumé, trop fragile.
4. Textes générés à l'avance par Ollama en local, contrôlés, relus, puis lus par l'API. ← retenu

## Décision
Option 4. `src/textes_ia.py` fait écrire le fait et la question par `llama3.2:3b` (température 0,1, seed 7), `qwen2.5:7b` en secours. Chaque texte passe les contrôles de `controler()` : chiffres présents dans les faits, ingrédients sur les étiquettes du compte, pas d'obligation ni de délai inventés, jamais « non conforme ». Une personne le relit avec `src/relire_textes.py`. L'API n'affiche que les textes « valide », avec `origine_textes`, `modele_textes` et `date_textes`.

## Conséquences
- Aucun LLM ne tourne pendant la démo : la réponse est immédiate et toujours la même.
- Un texte relu est figé, texte par texte. Si les chiffres changent, il devient périmé : l'API revient au gabarit et le contrôle du pipeline bloque jusqu'à la régénération.
- Chaque texte garde son modèle, sa date et sa `version_consigne` : on sait quoi régénérer quand la consigne change.
- Limite : pas de question libre du commercial. Les questions préparées (D25) restent dans le même circuit.
- Plus tard (V3) : le même modèle sur Cloud Run, avec la même relecture.
