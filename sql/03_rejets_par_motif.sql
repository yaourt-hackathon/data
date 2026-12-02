-- Pourquoi des fiches produits sont écartées en silver, et dans quelle proportion.
SELECT motif,
       COUNT(*) AS nb,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
FROM read_csv_auto('data/02_silver/produits/slv_msd_produits_sites_marques_rejets.csv')
GROUP BY motif
ORDER BY nb DESC