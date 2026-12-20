# Déploiement portfolio — Vercel + Render + Neon + Backblaze B2

Ce guide décrit une **démo publique gratuite sans carte bancaire** pour un
portfolio ou une soutenance. Ce n'est **pas** le déploiement de production
24/7 : pour cela, utiliser `compose.prod.yaml` sur un VPS avec
`docs/OPERATIONS.md`.

## Instance déployée (démo portfolio)

- **Frontend** : https://docuflow-aiproject.vercel.app
- **API** : https://docuflow-api-ti2d.onrender.com
- **Probes** : `/health/live` et `/health/ready`
- **Base** : Neon Free (PostgreSQL + pgvector), région Europe
- **Stockage** : Backblaze B2 Free (S3-compatible)
- **Assistant IA** : Groq (API compatible OpenAI, `openai/gpt-oss-120b`)

Les secrets restent uniquement dans les dashboards Vercel/Render et les
fichiers locaux ignorés par Git.

## Architecture

```text
Navigateur
   ↓ HTTPS
Vercel Hobby — apps/web (Next.js, routes BFF /api/*)
   ↓ HTTPS
Render Free — apps/api (FastAPI + worker OCR/RAG intégré)
   ├── Neon Free — PostgreSQL + pgvector
   ├── Backblaze B2 — stockage compatible S3
   └── Groq API — génération de réponses (compatible OpenAI)
```

- `compose.prod.yaml`, Caddy et MinIO ne sont pas utilisés dans ce mode.
- Le worker reste activé dans le processus API (`PROCESSING_WORKER_ENABLED=true`).
- La base et le stockage sont externes : Render Free n'a ni disque persistant ni
  PostgreSQL permanent.

## Limites à connaître

| Limite | Conséquence |
|---|---|
| Render Free : 512 Mo de RAM, 0,1 CPU | Les gros PDF/OCR peuvent être lents ou échouer |
| Render Free s'endort après 15 min sans trafic | Premier appel lent (~1 min de réveil) |
| Render Free : 750 h d'instance/mois | Suffisant pour un service qui dort, à surveiller si on le maintient éveillé |
| Vercel Functions : 4,5 Mo max par requête | Utiliser des PDF de démo de moins de 4 Mo |
| Render Free : pas de disque persistant | Stockage obligatoirement externe (S3) |
| Render Free : SMTP sortant 25/465/587 bloqué | Pas de Gmail SMTP ; le blueprint désactive la vérification email pour la démo (`REQUIRE_EMAIL_VERIFICATION=false`) |
| Neon/Supabase Free : ~0,5 Go de base | Suffisant pour une démo, pas pour de vrais volumes |
| Backblaze B2 Free : 10 Go | Suffisant pour une démo |
| Vercel Hobby | Usage personnel/non commercial uniquement |

> Pour une vraie production, revenir sur un VPS avec `compose.prod.yaml` :
> sauvegardes testées, SMTP, TLS Caddy, PostgreSQL/MinIO locaux ou managés.

---

## 0. Prérequis

- Dépôt GitHub public : `Lotfibelmedrek/docuflow-ai`, branche `main`.
- Un compte GitHub (pour Vercel et Render), sans carte bancaire.
- Ton `GOOGLE_CLIENT_ID` Google OAuth existant.
- Docker Desktop installé sur ton PC (pour lancer les migrations et le script de rôle PostgreSQL).
- Le fichier `render.yaml` à la racine du dépôt (fourni).

Ne mets jamais de mot de passe, clé S3 ou secret dans Git : tous les secrets
sont saisis dans les dashboards Render/Vercel ou dans des variables PowerShell
locales.

---

## 1. Créer la base PostgreSQL sur Neon

1. Va sur https://neon.com/ et connecte-toi avec GitHub.
2. Crée un projet, par exemple `docuflow-portfolio`, dans une région proche
   (Europe : Frankfurt ou Paris si disponible).
3. Dans **Connection Details**, choisis la connexion **directe** (sans
   `-pooler`) et note :
   - `host` (ex. `ep-xxxx.eu-central-1.aws.neon.tech`),
   - `database` : généralement `neondb`,
   - `user` propriétaire : généralement `neondb_owner`,
   - `password`.
4. Ouvre PowerShell dans le dossier du projet :

```powershell
cd C:\Users\belmedrek\Projects\docuflow-ai

$env:POSTGRES_HOST="<host-neon>"
$env:POSTGRES_PORT="5432"
$env:POSTGRES_DB="neondb"
$env:POSTGRES_USER="neondb_owner"
$env:POSTGRES_PASSWORD="<mot-de-passe-proprietaire-neon>"
$env:POSTGRES_SSL_MODE="require"

.\apps\api\.venv\Scripts\python.exe -m alembic -c .\apps\api\alembic.ini upgrade head
.\apps\api\.venv\Scripts\python.exe -m alembic -c .\apps\api\alembic.ini current
```

La dernière commande doit afficher la révision `8f3a1c7d9b2e` (ou la tête
courante des migrations). Les variables de processus priment sur le `.env`
local.

5. Génère un mot de passe dédié au rôle applicatif `docuflow_app` :

```powershell
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$env:APP_DB_PASSWORD = ([Convert]::ToBase64String($bytes) -replace '[+/=]','')
$env:APP_DB_PASSWORD
```

Copie la valeur affichée (43 caractères aléatoires, bien au-dessus du minimum
Neon de 60 bits d'entropie) : elle servira à Render pour `POSTGRES_PASSWORD`.
Ne confonds pas avec le mot de passe propriétaire de Neon.

6. Récupère l'URL de connexion propriétaire Neon (directe, avec
   `?sslmode=require`) et crée le rôle applicatif avec `psql` via Docker :

```powershell
$env:NEON_OWNER_URL="postgresql://neondb_owner:<mot-de-passe-proprietaire>@<host-neon>/neondb?sslmode=require"

docker run --rm -v "${PWD}\scripts:/scripts:ro" pgvector/pgvector:0.8.7-pg17 `
  psql "$env:NEON_OWNER_URL" -v ON_ERROR_STOP=1 `
  -v app_user=docuflow_app `
  -v app_password="$env:APP_DB_PASSWORD" `
  -v db_name=neondb `
  -f /scripts/provision_db_roles.sql
```

Vérifie que le rôle existe et n'est pas superuser :

```powershell
docker run --rm pgvector/pgvector:0.8.7-pg17 psql "$env:NEON_OWNER_URL" -c "\du"
```

> Le rôle `neondb_owner` de Neon peut exécuter `CREATE ROLE` (il a `CREATEROLE`).
> Si Neon refuse, arrête-toi et demande de l'aide : ne crée pas `docuflow_app`
> depuis la console Neon (un rôle créé là-bas reçoit le membership
> `neon_superuser`, trop privilégié) et ne donne jamais le rôle propriétaire à
> l'API. Ne lance pas ce script dans l'éditeur SQL Neon (l'historique garde le
> mot de passe) : utilise `psql` via Docker comme ci-dessus.

---

## 2. Créer le stockage S3 gratuit sur Backblaze B2

1. Va sur https://www.backblaze.com/cloud-storage et crée un compte B2.
   L'offre gratuite inclut 10 Go de stockage. Si une carte est demandée à
   l'inscription, arrête-toi et on basculera sur Supabase Storage.
2. Crée un bucket **privé**, par exemple `docuflow-documents-portfolio`.
3. Dans **Application Keys**, crée une clé limitée à ce bucket avec accès
   lecture/écriture.
4. Note :
   - `keyID` → `S3_ACCESS_KEY` sur Render ;
   - `applicationKey` → `S3_SECRET_KEY` sur Render ;
   - région du bucket, par exemple `us-west-004` → `S3_REGION` ;
   - endpoint S3, par exemple `https://s3.us-west-004.backblazeb2.com` →
     `S3_ENDPOINT_URL` ;
   - nom du bucket → `S3_BUCKET_NAME`.

Le bucket peut rester privé : l'API gère les accès aux fichiers.

---

## 3. Déployer l'API sur Render

1. Va sur https://dashboard.render.com/ et connecte-toi avec GitHub.
2. Clique sur **New +** → **Blueprint**.
3. Sélectionne le dépôt `Lotfibelmedrek/docuflow-ai`, branche `main`.
4. Render lit `render.yaml` et crée le service Docker **docuflow-api**
   (plan Free, région Frankfurt).
5. Renseigne les variables demandées :

| Variable | Valeur |
|---|---|
| `POSTGRES_HOST` | host Neon (sans `https://`, sans port) |
| `POSTGRES_PASSWORD` | `$env:APP_DB_PASSWORD` généré à l'étape 1 |
| `GOOGLE_CLIENT_ID` | ton Client ID Google OAuth |
| `FRONTEND_URL` | l'URL Vercel exacte, ou une URL temporaire `https://placeholder.vercel.app` que tu corrigeras après |
| `CORS_ORIGINS` | la même URL Vercel exacte (sans slash final) |
| `S3_ENDPOINT_URL` | endpoint B2, ex. `https://s3.us-west-004.backblazeb2.com` |
| `S3_ACCESS_KEY` | `keyID` Backblaze |
| `S3_SECRET_KEY` | `applicationKey` Backblaze |
| `S3_BUCKET_NAME` | nom exact du bucket |
| `S3_REGION` | région B2, ex. `us-west-004` |

`JWT_SECRET_KEY` et `DOCUFLOW_PROXY_SECRET` sont générés automatiquement par
Render. Les autres valeurs (`POSTGRES_DB=neondb`, `POSTGRES_USER=docuflow_app`,
`POSTGRES_SSL_MODE=require`, worker, etc.) viennent de `render.yaml`.

6. Lance le déploiement et attends que le service soit **Live**.
7. Note l'URL publique, par exemple :

```text
https://docuflow-api.onrender.com
```

Si le nom est déjà pris, Render peut demander un autre nom ; utilise alors
l'URL réelle du service.

8. Dans le dashboard Render → **docuflow-api** → **Environment**, copie la
valeur de `DOCUFLOW_PROXY_SECRET` (elle sera à mettre sur Vercel).
9. Vérifie l'API :

```powershell
Invoke-RestMethod https://docuflow-api.onrender.com/health/live
Invoke-RestMethod https://docuflow-api.onrender.com/health/ready
```

`/health/ready` doit confirmer PostgreSQL, le stockage S3 et le worker. Le
premier appel peut attendre le réveil du service (~1 min).

---

## 4. Déployer le frontend sur Vercel

1. Va sur https://vercel.com/ et connecte-toi avec GitHub.
2. **Add New…** → **Project** → importe `Lotfibelmedrek/docuflow-ai`.
3. Configure le projet :
   - **Root Directory** : `apps/web` (clique sur Edit et sélectionne `apps/web`)
   - Framework : **Next.js**
   - Build Command : `npm run build`
   - Install Command : `npm ci`
4. Ajoute les variables d'environnement **avant** le premier déploiement :

| Variable | Valeur |
|---|---|
| `DOCUFLOW_API_URL` | `https://docuflow-api.onrender.com` |
| `DOCUFLOW_PROXY_SECRET` | valeur copiée depuis Render |
| `NEXT_PUBLIC_GOOGLE_CLIENT_ID` | même Client ID Google que `GOOGLE_CLIENT_ID` |

5. Déploie. Vercel fournit une URL du type :

```text
https://docuflow-ai-xxxx.vercel.app
```

6. Retourne sur Render → **Environment** et remplace `FRONTEND_URL` et
   `CORS_ORIGINS` par l'URL Vercel exacte, sans slash final. Sauvegarde :
   Render redéploie automatiquement.
7. Ajoute cette origine dans Google Cloud Console :
   - https://console.cloud.google.com/
   - **APIs & Services** → **Credentials** → ton **OAuth 2.0 Client ID**
   - **Authorized JavaScript origins** : ajoute `https://docuflow-ai-xxxx.vercel.app`
   - **Save**

---

## 5. Tester la démo

```powershell
Invoke-RestMethod https://docuflow-ai-xxxx.vercel.app/api/health
Invoke-RestMethod https://docuflow-ai-xxxx.vercel.app/api/health/google
```

Dans `/api/health/google`, vérifie :

- `client_ids_match: true`
- `backend_reachable: true`

Puis dans un navigateur en navigation privée :

1. Ouvre `https://docuflow-ai-xxxx.vercel.app`.
2. Connecte-toi avec Google.
3. Upload un petit PDF de moins de 4 Mo.
4. Attends le traitement OCR/RAG et vérifie le document dans l'interface.
5. En cas d'erreur, regarde les logs Render (**Logs**) et Vercel (**Functions**).

---

## 6. Dépannage rapide

- **Render ne démarre pas / healthcheck échoue** : vérifie que l'image écoute
  bien sur `$PORT` (le `Dockerfile` de l'API le fait déjà) et que toutes les
  variables obligatoires sont renseignées dans Render.
- **Erreur SSL PostgreSQL** : `POSTGRES_SSL_MODE=require` doit être présent, et
  le host doit être celui de Neon sans `https://`.
- **Erreur stockage** : vérifie `S3_ENDPOINT_URL`, `S3_REGION`,
  `S3_BUCKET_NAME` et que la clé B2 a accès au bucket.
- **Upload 413 / FUNCTION_PAYLOAD_TOO_LARGE** : le fichier dépasse la limite
  Vercel de 4,5 Mo. Teste avec un PDF plus petit.
- **Google Sign-In ne marche pas** : l'origine Vercel doit être exactement celle
  du navigateur (sans slash final), et
  `GOOGLE_CLIENT_ID = NEXT_PUBLIC_GOOGLE_CLIENT_ID`.
- **Premier chargement long** : Render Free dort après 15 min ; le premier
  appel réveille le service en environ une minute.
- **Emails** : la vérification email est désactivée pour la démo. Pour
  l'activer, configure un SMTP accessible sur un port non bloqué par Render
  (Render Free bloque 25/465/587) puis remets
  `REQUIRE_EMAIL_VERIFICATION=true`.

---

## 7. Passer plus tard en production

Pour un client ou de vrais utilisateurs, ne reste pas sur cette architecture
gratuite : migre vers un VPS avec `compose.prod.yaml` et `docs/OPERATIONS.md`
(PostgreSQL + pgvector, MinIO, Caddy, sauvegardes et restore-drill testés,
SMTP, domaine dédié).
