# Clipio — moteur cloud

Monte les vidéos envoyées depuis le tableau de bord Clipio : légendes IA par réseau (Gemini) et version 9:16 1080x1920.
Lancé automatiquement par le tableau de bord (repository_dispatch « monter »).

Secrets du dépôt : `WORKER_URL`, `SYNC_TOKEN`, `GEMINI_KEY`.

créé par iAiser

## Presse par pays (presse.py)
- Flash info (Short) : 3 éditions par jour et par pays (France, Algérie, États-Unis), à partir des vraies dépêches.
- Journal du soir (vidéo longue) : prêt dès 17 h 30, mis en ligne à 20 h, heure du pays.
- Chaque phrase est relue contre sa source, et chaque chiffre doit s'y trouver ; sinon elle est retirée.
- Réglages dans la base : `par_jour` de chaque niche (0 = arrêtée), `campagnes` = 0 ou 1.
