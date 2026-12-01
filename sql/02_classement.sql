-- Le classement de la liste d'appels, refait avec une fonction de fenêtre.
-- Même ordre que pandas : score, puis nb_probable, puis compte_id.
SELECT evenement_id,
       groupe_appel,
       compte_id,
       nom_compte,
       score,
       ROW_NUMBER() OVER (
         PARTITION BY evenement_id, groupe_appel
         ORDER BY score DESC, nb_probable DESC, compte_id
       ) AS rang
FROM read_csv_auto('data/04_mart/mrt_liste_appels.csv')
ORDER BY evenement_id, groupe_appel, rang