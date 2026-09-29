# My Watch List

Application Django de gestion de watchlist de séries, alimentée par l'API [TMDB](https://developer.themoviedb.org/docs/getting-started).

## Fonctionnalités

- Watchlist : ajouter un titre à la main, marquer comme vu, retirer.
- 3 boutons qui appellent TMDB et ajoutent 10 séries populaires à la watchlist :
  Netflix, Amazon Prime Video, Apple TV (les séries déjà présentes sont ignorées).
- Pages « Explorer » et endpoints JSON :

| Endpoint | Contenu |
| --- | --- |
| `GET /api/series/action-adventure/` | 10 séries du genre « Action & Adventure » |
| `GET /api/series/top-netflix/` | 10 séries les mieux notées sur Netflix |
| `GET /api/series/top-amazon-prime/` | 10 séries les mieux notées sur Amazon Prime Video |
| `GET /api/series/top-apple-tv/` | 10 séries les mieux notées sur Apple TV |

La même liste est visible dans le navigateur sur `/explore/<catégorie>/`.

## Installation

```
python -m venv .env
.env\Scripts\activate
pip install django
python manage.py migrate
```

Créez un fichier `tmdb.env` à la racine (il n'est pas versionné) avec votre
« API Read Access Token » TMDB (Paramètres → API sur themoviedb.org) :

```
TMDB_API_TOKEN=eyJhbGciOi...
# optionnels
TMDB_REGION=FR
TMDB_LANGUAGE=fr-FR
```

Puis `python manage.py runserver`.

## Connexion avec FranceConnect

La page de login propose « Se connecter avec FranceConnect » (sandbox FranceConnect v2),
implémenté avec [mozilla-django-oidc](https://github.com/mozilla/mozilla-django-oidc) et un
backend dédié (`franceconnect/auth.py`). À la première connexion, un compte local est créé
automatiquement et lié à l'identifiant FranceConnect de l'usager (`sub`).

Les URLs de retour déclarées chez FranceConnect sont `http://localhost:8080/callback` et
`http://localhost:8080/logout-callback`. Il faut donc lancer le serveur ainsi et naviguer sur
**http://localhost:8080** (pas 127.0.0.1, sinon le cookie de session est perdu au retour) :

```
python manage.py runserver localhost:8080
```

Par défaut, l'app utilise les clés de test de l'exemple officiel
(`france-connect/service-provider-example`). Pour utiliser vos propres clés du bac à sable
(espace partenaires FranceConnect), créez un fichier `franceconnect.env` :

```
FC_CLIENT_ID=...
FC_CLIENT_SECRET=...
```

Les URLs de retour sont calculées depuis l'adresse du site (`<site>/callback` et
`<site>/logout-callback`) : elles doivent être déclarées à l'identique chez FranceConnect.

Comptes de test : https://github.com/france-connect/sources/blob/main/docker/volumes/fcp-low/mocks/idp/databases/citizen/base.csv

## Connexion avec Google

Le bouton « Se connecter avec Google » apparaît sur la page de login dès que des clés sont
configurées. Comme pour FranceConnect, le compte est créé à la première connexion et lié à
l'identifiant Google (`sub`), jamais à l'email.

1. Sur https://console.cloud.google.com/apis/credentials : « Créer des identifiants » →
   « ID client OAuth » → type « Application Web » (configurer l'écran de consentement si
   demandé, en mode Test, en ajoutant votre adresse Gmail comme utilisateur test).
2. URI de redirection autorisée : `http://localhost:8080/google/callback/`
3. Créez un fichier `google.env` à la racine (non versionné) :

```
GOOGLE_CLIENT_ID=xxxx.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
```

## Tests

```
python manage.py test tasks
```
