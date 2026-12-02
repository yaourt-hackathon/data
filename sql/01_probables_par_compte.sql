-- Produits en exposition probable, par événement et par compte.
-- Même chiffre que nb_probable dans mrt_liste_appels (calculé par pandas).
SELECT i.evenement_id,
       m.compte_id,
       COUNT(*) AS nb_probable
FROM read_csv_auto('data/03_gold/gld_fct_impact_produit.csv', all_varchar = true) AS i
JOIN read_csv_auto('data/02_silver/clients/slv_ref_marques_comptes.csv', all_varchar = true) AS m
  USING (marque)
WHERE i.niveau = 'probable'
GROUP BY i.evenement_id, m.compte_id
ORDER BY i.evenement_id, nb_probable DESC