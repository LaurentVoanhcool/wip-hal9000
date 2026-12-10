# SUPERMAN

Atelier IA local complet, installe par un seul fichier : `superman.bat`.

## Composants installes

| Composant | Role | Installation |
|---|---|---|
| Python 3.12 | Langage de base | telecharge et installe silencieusement depuis python.org |
| Git | gestion de versions, clonage | silencieux : winget d'abord, sinon release officielle |
| Open WebUI | interface de chat principale | pip, dans un venv dedie (`venv\`) |
| Text-Generation-WebUI | interface alternative | archive portable officielle (zip windows, dermiere release) |
| AutoGen | agents IA | pip install pyautogen |
| Scrapy | scraping web | pip |
| Trafilatura | extraction de contenu web | pip |
| Newspaper3k | extraction d'articles de presse | pip |
| SeleniumBase | scraping avance anti-bots | pip |

Pas d'Ollama : la puissance vient des cles API Agnes de l'utilisateur.

## Cles API

`superman.bat` ouvre notepad sur `api_keys.txt` : tu colles tes cles Agnes
une par ligne. Ce fichier est dans `.gitignore` — il ne part JAMAIS sur
GitHub. Aucune cle n'est embarquee dans le depot, codee ou pas.

## Demarrage

- Open WebUI : `venv\Scripts\open-webui serve` puis http://localhost:8080
  (Settings -> Connections -> OpenAI API : `http://apihub.agnes-ai.com/v1`
  + une de tes cles)
- Text-Generation-WebUI : `text-generation-webui\start_windows.bat`
  puis http://localhost:7860
- AutoGen / scraping : scripts Python lances avec `venv\Scripts\python.exe`

Relancer `superman.bat` plus tard : il verifie, repare, ne casse rien.
