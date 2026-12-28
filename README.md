# Vinted photos

Application Windows qui sauvegarde automatiquement les photos des annonces de profils Vinted.
Interface en français, anglais, espagnol, allemand et italien.

*Windows app that automatically backs up the photos of listings from Vinted profiles.
Available in English, French, Spanish, German and Italian.*

## Installation

1. Télécharge `VintedPhotos.exe` depuis la page [Releases](../../releases/latest).
2. Lance-le : il s'installe pour ton compte, sans droits administrateur.
3. Choisis la langue, le dossier des photos et le démarrage avec Windows.

Le fichier n'est pas signé : Windows peut afficher « Windows a protégé votre ordinateur ».
Clique sur « Informations complémentaires », puis « Exécuter quand même », ou construis-le toi-même (voir plus bas).

Nécessite Windows 10 ou 11 (64 bits) avec le composant WebView2, déjà présent sur Windows 11.

## Fonctions

- Suivi de plusieurs profils, vérification toutes les 5 minutes (réglable).
- Les photos restent sur le PC même quand l'annonce est retirée ou vendue.
- Recherche, filtre « en ligne » / « retirées », téléchargement d'un profil en ZIP.
- Fonctionne en arrière-plan, avec une icône près de l'horloge et des notifications.
- Changement du dossier des photos, avec déplacement de celles déjà enregistrées.
- Aucune donnée envoyée ailleurs : l'application ne contacte que Vinted, et son interface n'est accessible que depuis le PC.

La désinstallation (Paramètres de Windows, Applications installées) ne supprime jamais les photos.

## Construire le .exe

Avec Python 3.14 :

```powershell
powershell -ExecutionPolicy Bypass -File windows\build.ps1
```

Le résultat est dans `dist\VintedPhotos.exe`.

- `web/` : interface et récupération des photos. Traductions dans `web/i18n.py`.
- `windows/` : fenêtre, installateur et paramètres.
- `vinted_photos.py` : ancienne version en ligne de commande, indépendante de l'application.

## À savoir

Projet indépendant, sans lien avec Vinted. L'application lit des pages que Vinted peut modifier à tout moment :
elle peut donc cesser de fonctionner. Les photos appartiennent à leurs auteurs. Respecte leurs droits, leur vie privée
et les conditions d'utilisation de Vinted, et ne republie pas les photos de quelqu'un sans son accord.
