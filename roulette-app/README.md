# Roulette Banana Padel

Mini-application Node.js en JavaScript, sans dépendance externe. Les réservations,
les lots et les résultats sont stockés dans des fichiers JSON.

## Lancer en local

Node.js 20 ou plus récent est requis.

```powershell
cd roulette-app
node server.js
```

Ouvre ensuite <http://localhost:3000>. La roulette lit `RESEND_API_KEY` depuis
l’environnement du serveur ou, à défaut, depuis le fichier `.env` à la racine du
dépôt ; la clé n’a pas besoin d’être copiée dans ce projet.

## Ajouter les réservations

Au premier lancement, l’application crée `data/reservations.json` et
`data/results.json` s’ils n’existent pas. Édite `data/reservations.json` avant le jeu :

```json
[
  {
    "reservationNumber": "RES-0042",
    "reservationName": "Martin"
  }
]
```

Les deux valeurs doivent être des chaînes de caractères. La casse, les accents et
les espaces superflus sont ignorés lors de la vérification.

## Lots et résultats

- `data/prizes.json` configure les libellés : raquette HEAD (100 €), crédits de
  20 € + boîte de balles (10 cases) et crédits de 5 € (39 cases).
- Chaque réservation ne peut jouer qu'une fois. Le tirage est effectué côté serveur
  et le résultat est immédiatement enregistré dans `data/results.json`.
- Les probabilités restent fixes à chaque tour : le stock de lots n'est pas consommé.
- Après le tirage, le résultat est envoyé à `roc4invest@gmail.com` via Resend.
  Si l'envoi échoue, le lot reste enregistré et le bouton permet de réessayer.
- Les fichiers `data/` ne sont pas servis par le serveur web.

Les polices Janda Manatee Solid et Montserrat, ainsi que le logo, sont servis depuis
`assets/fonts/` et `assets/images/` à la racine du dépôt.

## Tests

```powershell
node --test test/server.test.js
```

## Déploiement

Le fichier JSON convient à une petite installation exécutée par un seul processus
Node.js. Sauvegarde `data/results.json` régulièrement. Ne lance pas plusieurs
instances en parallèle : pour cela, il faudra migrer vers une vraie base de données.

La vérification numéro + nom est volontairement légère ; elle ne remplace pas une
authentification forte. Pour une utilisation publique, déploie derrière HTTPS et
ajoute une limitation des tentatives de connexion.
