# Usine à vidéos TikTok

Chaque matin, sans ordinateur allumé, cette application :

1. récupère les tendances du jour en France (Google Trends) et des sujets qui marchent toujours ;
2. choisit le sujet et écrit un script de 61 à 75 s (Gemini, offre gratuite) : épisode de la série
   « De l'Algérie à la France » certains jours, sujet tendance les autres jours ;
3. génère une voix off française naturelle (voix Microsoft Edge, gratuite) ;
4. anime de vrais personnages 3D réutilisables avec Blender (gratuit) : mascotte lion, supporters aux couleurs des équipes,
   personnages de la série ; bouche synchronisée sur la voix, clignements, gestes, stade, caméra plan par plan
   (secours automatique : séquences Pexels ou images IA si le rendu 3D échoue) ;
5. fait le montage : 1080 × 1920, sous-titres dynamiques mot par mot, accroche, mots forts, ambiance de stade,
   sifflet, clameur et transitions sonores (sons synthétisés, libres de droits) ;
6. exporte un MP4 vertical 1080 × 1920 et te l'envoie sur Telegram avec la légende, les hashtags et l'heure de publication conseillée ;
7. garde l'historique et s'appuie sur les statistiques pour améliorer les vidéos suivantes.

Tu n'as plus qu'à regarder la vidéo et à la publier si elle te plaît.

**Coût : 0 €.** Tout tourne sur GitHub Actions. Le rendu 3D prend environ 45 à 90 minutes par vidéo :
utilise un dépôt **public** (minutes illimitées et gratuites ; tes clés restent secrètes). En dépôt privé,
les 2 000 minutes gratuites par mois suffisent à peine, et GitHub met simplement la tâche en pause sans rien facturer.

## Installation (une seule fois, environ 20 minutes)

### 1. Créer les 3 clés gratuites
| Clé | Où | Nom du secret |
|---|---|---|
| Gemini | aistudio.google.com → « Get API key » | `GEMINI_API_KEY` |
| Pexels (facultatif, secours) | pexels.com/api → « Your API key » | `PEXELS_API_KEY` |
| Bot Telegram | Dans Telegram, écris à **@BotFather** → `/newbot` → copie le jeton | `TELEGRAM_BOT_TOKEN` |
| (automatique) | Envoie simplement « Bonjour » à ton bot : l'application trouve ton identifiant seule | `TELEGRAM_CHAT_ID` facultatif |

### 2. Créer le dépôt GitHub
1. Crée un compte sur github.com (gratuit).
2. « New repository », nom `tiktok-auto`, **Private**, puis crée-le.
3. Envoie tous les fichiers de ce dossier dans le dépôt (Claude peut le faire pour toi si tu lui donnes accès au dépôt).

### 3. Ajouter les secrets
Dépôt → **Settings → Secrets and variables → Actions → New repository secret**, puis ajoute les 4 secrets du tableau.

### 4. Lancer un premier test
Dépôt → **Actions → Vidéo TikTok du jour → Run workflow**. Environ 8 minutes plus tard, la vidéo arrive sur Telegram.
Ensuite, elle se lance toute seule chaque matin vers 6 h 17 (heure de Paris).

## Réglages (fichier `app/config.py` ou variables d'environnement)
- `TTS_VOICE` : `fr-FR-HenriNeural` (homme), `fr-FR-DeniseNeural` ou `fr-FR-VivienneMultilingualNeural` (femme).
- `SCHEDULE` (app/config.py) : foot 3D lundi, mercredi, jeudi, samedi ; série mardi et vendredi ; sujet viral le dimanche.
- Musique de fond : ajoute plutôt un son tendance directement dans TikTok au moment de publier (meilleur pour l'algorithme et sans risque de droits d'auteur).

## Règles TikTok respectées
- Contenu original uniquement, aucun faux abonné ni fausse vue.
- Pense à activer **« Contenu généré par l'IA »** au moment de publier.
- Publication manuelle après ta validation. La publication automatique par l'API officielle de TikTok demande une application
  approuvée par TikTok : sans approbation, les vidéos ne peuvent être publiées qu'en privé.

## Tester sans réseau
```
OFFLINE=1 python main.py
```
Ce mode produit une vidéo complète, mais avec une voix muette et des fonds générés : il sert à vérifier le montage.

## Vidéos « pays personnifiés » (France vs Algérie, style Pixar)
Chaque dossier de `episodes/` contient 4 images (créées avec ChatGPT) et un fichier `episode.json`
(dialogues, scènes, repères des visages). À l'exécution suivante, l'application :
- génère une voix française naturelle **différente pour chaque personnage** (voix Microsoft Edge, gratuites) ;
- anime les images : bouche calée sur la voix réelle, têtes, clignements, gestes, drapeaux, caméra ;
- ajoute les sous-titres mot par mot, la musique **très basse sous les dialogues** (environ -21 dB) et les bruitages ;
- envoie le MP4 sur Telegram, puis note l'épisode comme fait (`data/pays_done.json`).

Test sans réseau : `PAYS_TEST_AUDIO=1 python -m app.pays episodes/france_algerie_vaisselle`

## Dessin animé automatique du jour (mode par défaut)
Chaque matin, sans aucune intervention : tendances Google + actualité Google News → Gemini choisit le sujet au plus
fort potentiel et écrit un sketch de 20-30 s (accroche dès la 1re seconde, chute drôle) → images style film
d'animation 3D (Pollinations, gratuit) → repérage automatique des visages → **2 plans vraiment animés** (corps,
bras, jambes, caméra) par Wan 2.2 sur Hugging Face (gratuit, environ 3 animations par jour avec un compte gratuit) →
plans dialogués avec bouche synchronisée, zooms, secousses, rires → voix Edge par personnage → Telegram.

Secrets facultatifs mais conseillés (gratuits) :
| Secret | Où | Pourquoi |
|---|---|---|
| `HF_TOKEN` | huggingface.co → Settings → Access Tokens → « Read » | quota d'animation IA plus fiable |
| `POLLINATIONS_API_KEY` | enter.pollinations.ai | génération d'images plus fiable |

Le déroulé de chaque rendu (sans aucune clé) est publié sur la branche `apercu` : `report.json` + `apercu.jpg`.

## Vidéo du jour (depuis le 07/12/2026)
- **2 h 37** (heure de Paris) : le Studio 3D (`studio3d.yml`) écrit le sketch de 30 s, génère les voix **Piper**, rend la 3D
  Blender sur 20 machines GitHub gratuites, incruste le logo 586 AI et les sous-titres animés, puis contrôle la vidéo
  (durée, son, images, réécoute des voix par Whisper, regard de Gemini). Une vidéo refusée n'est jamais livrée.
- La vidéo validée est déposée sur la branche `livraison` et **archivée pour toujours** dans les *Releases* du dépôt.
- **7 h 00** : `envoyer.yml` l'envoie sur Telegram ; une tâche Claude l'envoie aussi dans Claude avec l'analyse du compte.
- Rien n'est publié sur TikTok sans validation.

### Crédits des voix (licence CC BY 4.0)
Voix de synthèse Piper (rhasspy/piper-voices) entraînées sur le corpus SIWIS (voix féminine) et sur
Multilingual LibriSpeech (Pratap et al., 2020) pour les voix masculines. Licence CC BY 4.0 : usage commercial autorisé avec mention.
