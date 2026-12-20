# DocuFlow AI — fiche projet portfolio

## Pitch court

DocuFlow AI est une plateforme SaaS multi-tenant qui transforme des documents
métier (PDF, scans, images) en données exploitables : OCR, classification,
extraction de champs, workflow de validation et assistant IA qui répond avec
sources à partir des documents du workspace.

## Pitch long

DocuFlow AI permet aux équipes d'importer leurs factures, bons de commande,
devis, reçus et contrats, puis d'extraire automatiquement le texte et les
champs clés. Les documents passent par un pipeline OCR/extraction, sont
classés et enrichis avec un LLM compatible OpenAI, puis validés dans un
workflow de review avec historique et audit. Un assistant documentaire
retrouve les passages pertinents via une recherche hybride (full-text
PostgreSQL + embeddings pgvector) et répond avec citations de pages tout en se
protégeant des injections de prompt. Le tout est déployé gratuitement en
ligne (Vercel + Render + Neon + Backblaze B2) avec authentification Google.

## Liens

- **Démo en ligne** : https://docuflow-aiproject.vercel.app
- **Code source** : https://github.com/Lotfibelmedrek/docuflow-ai
- **Santé API** : https://docuflow-api-ti2d.onrender.com/health/live

## Ce que j'ai construit

- Frontend Next.js App Router (TypeScript) avec routes BFF sécurisées
- API FastAPI async + SQLAlchemy + migrations Alembic
- Authentification Google Identity Services, sessions JWT avec refresh
  rotation et détection de réutilisation
- Upload PDF/JPEG/PNG, extraction PyMuPDF, OCR RapidOCR pour les scans
- Classification et extraction de champs métier, avec fallback déterministe
- Workflow de review (approuver / rejeter / corriger), historique et audit
- Assistant IA RAG : recherche lexicale + vectorielle pgvector, citations,
  quotas, rate limiting, défense contre les injections de prompt
- Analytique métier (montants, fournisseurs, échéances, confiance) + export CSV
- Stockage S3-compatible privé avec URLs signées
- Observabilité : logs JSON, métriques, probes `/health/live` et `/health/ready`
- CI GitHub Actions : tests unitaires + intégration, lint, type-check, scan de
  secrets, build et scan d'images Docker

## Stack technique

`Next.js` · `React` · `TypeScript` · `FastAPI` · `Python` · `SQLAlchemy` ·
`Alembic` · `PostgreSQL` · `pgvector` · `Docker` · `Backblaze B2 (S3)` ·
`Groq / OpenAI-compatible LLM` · `PyMuPDF` · `RapidOCR` · `Vercel` · `Render` ·
`Neon` · `GitHub Actions`

## Points forts à mentionner en entretien

1. **Architecture multi-tenant** : isolation par organisation, rôles et
   vérification d'appartenance sur chaque requête.
2. **RAG hybride** : full-text PostgreSQL + similarité vecteurs pgvector,
   fusion des candidats, citations et garde-fous prompt-injection.
3. **Résilience IA** : si le fournisseur LLM est indisponible ou en erreur,
   l'application retombe automatiquement sur une analyse déterministe et une
   réponse extractive sans casser l'expérience.
4. **Déploiement 0 €** : Vercel Hobby + Render Free + Neon Free + Backblaze B2
   Free, avec gestion des limites (cold start, upload < 4 Mo, worker intégré).
5. **Qualité** : tests backend, tests d'intégration, CI complète, scan de
   secrets, validation des variables d'environnement.

## Défis techniques résolus

- Authentification Google (ID token vérifié côté API + sessions JWT).
- Pipeline OCR asynchrone avec worker intégré et jobs durables.
- Stockage objet S3-compatible compatible Backblaze B2, avec nettoyage des
  variables collées avec des espaces/retours à la ligne.
- Appels LLM compatibles OpenAI derrière Cloudflare (User-Agent explicite).
- Déploiement sans carte bancaire avec contraintes de mémoire et de taille
  de requête.

## Checklist démo / captures d'écran

- [ ] Capture page de connexion (`docs/screenshots/login.png`)
- [ ] Capture dashboard avec document traité (`docs/screenshots/dashboard.png`)
- [ ] Capture assistant IA avec sources (`docs/screenshots/assistant.png`)
- [ ] Préparer un PDF de démo < 4 Mo
- [ ] Tester le parcours en navigation privée : connexion Google → upload →
      question à l'assistant
- [ ] Rappeler sur le portfolio : premier chargement 30–60 s (Render Free) et
      PDF < 4 Mo

## Description courte pour un portfolio

> Plateforme SaaS de gestion documentaire intelligente : OCR, extraction de
> champs par IA, workflow de validation et assistant RAG avec citations.
> Construite avec Next.js, FastAPI, PostgreSQL/pgvector, Docker et déployée en
> ligne gratuitement.
