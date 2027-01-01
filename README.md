# BananaScrap

Dépôt regroupant les automatisations Banana Padel, leurs ressources partagées et
l'application de roulette.

## Organisation

- `automation/daily_statistics/` : statistiques quotidiennes et génération des
  stories ; les fichiers produits et le modèle HTML sont dans `results/`.
- `automation/light_management/` : automatisation de l'éclairage et ses tests.
- `assets/` : polices, images et fonds partagés.
- `roulette-app/` : application Node.js indépendante.
- `src/old/` : anciens scripts conservés à titre d'archive.
- `.github/workflows/` : workflows des automatisations planifiées.

Les secrets locaux peuvent être placés dans `.env` à la racine. Les workflows
GitHub Actions utilisent les secrets configurés dans le dépôt.

## Exécuter et tester

Depuis la racine du dépôt :

```powershell
python -m pip install -r automation/daily_statistics/requirements.txt
python -m automation.daily_statistics.GetDailyStatistics
python -m pip install -r automation/daily_statistics/requirements_story.txt
python automation/daily_statistics/GenerateStoryFull.py
python -m automation.daily_statistics.livexperience_api 2026-12-31
python -m unittest automation.daily_statistics.tests.test_livexperience_api
python -m unittest automation.daily_statistics.tests.test_get_daily_statistics
python -m unittest automation.daily_statistics.tests.test_liveexperience_reports

python -m pip install -r automation/light_management/requirements.txt
python -m automation.light_management.LightMgmt
python -m unittest discover -s automation/light_management/tests
```

Les automatisations récupèrent les réservations directement via l'API HTTP de
LiveExperience, sans navigateur. Elles utilisent `APP_LOG` et `APP_PWD` dans
`.env`. Le script manuel `GenerateStoryFull.py` conserve ses dépendances
Selenium et Pillow, installées séparément avec `requirements_story.txt`.
La gestion des lumières envoie maintenant les commandes physiques à Tuya ;
vérifie les identifiants et l'appareil configurés avant d'activer le workflow.

La roulette se lance depuis son dossier avec `npm start` et se teste avec
`npm test`. Voir [roulette-app/README.md](roulette-app/README.md) pour son
fonctionnement et son déploiement.
