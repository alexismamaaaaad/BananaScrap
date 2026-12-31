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
python automation/daily_statistics/GetDailyStatistics.py
python automation/daily_statistics/GenerateStoryFull.py

python -m pip install -r automation/light_management/requirements.txt
python automation/light_management/LightMgmt.py
python -m unittest discover -s automation/light_management/tests
```

La roulette se lance depuis son dossier avec `npm start` et se teste avec
`npm test`. Voir [roulette-app/README.md](roulette-app/README.md) pour son
fonctionnement et son déploiement.
