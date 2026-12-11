# SUPERMAN

Atelier IA local complet, installe par un seul fichier : `superman.bat`.

## Composants installes

| Composant | Role | Installation |
|---|---|---|
| Python 3.12 | Langage de base | telecharge et installe silencieusement depuis python.org |
| Git | gestion de versions, clonage | silencieux : winget d'abord, sinon release officielle |
| Open WebUI | interface de chat principale | pip, dans un venv dedie (`venv_ui\`) |
| Text-Generation-WebUI | interface alternative | archive portable officielle (zip windows, dermiere release) |
| AutoGen | agents IA | pip install pyautogen==0.2.32 — l API classique, module `autogen` (au-dela, pyautogen n est plus qu un proxy vers le nouvel autogen-agentchat) |
| Scrapy | scraping web | pip |
| Trafilatura | extraction de contenu web | pip |
| Newspaper3k | extraction d'articles de presse | pip + lxml[html-clean] — requis depuis lxml 6 |
| SeleniumBase | scraping avance anti-bots | pip |

Pas d'Ollama : la puissance vient des cles API Agnes de l'utilisateur.

## Deux environnements separes - c est voulu

- `venv_ui\` : Open WebUI, seul. Ses contraintes de versions sont fortes
  et melangees aux outils, pip retrograde seleniumbase vers des versions
  antiques cassees - verifie en test reel.
- `venv\` : AutoGen 0.2.32 + Scrapy + Trafilatura + Newspaper3k +
  SeleniumBase + lxml[html-clean]. Teste ensemble : tout importe.

## Cles API

`superman.bat` ouvre notepad sur `api_keys.txt` : tu colles tes cles Agnes
une par ligne. Ce fichier est dans `.gitignore` — il ne part JAMAIS sur
GitHub. Aucune cle n'est embarquee dans le depot, codee ou pas.

## Demarrage

- Open WebUI : `venv_ui\Scripts\open-webui serve` puis http://localhost:8080
  (Settings -> Connections -> OpenAI API : `http://apihub.agnes-ai.com/v1`
  + une de tes cles)
- Text-Generation-WebUI : `text-generation-webui\start_windows.bat`
  puis http://localhost:7860
- AutoGen / scraping : scripts Python lances avec `venv\Scripts\python.exe`

Relancer `superman.bat` plus tard : il verifie, repare, ne casse rien.
