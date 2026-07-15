<<<<<<< HEAD
PREREQUISITES:
1. Docker Desktop
2. Git (optional, download zip instead)

To run the app 
1. Clone the repo to your PC
2. Change the .env.example to .env and fill in the values
3. CD into the folder where you cloned the repo
4. run docker compose up --build
(Note: this project was setup on older fujitsu hardware, if running on more recent adjust the requirements.txt by removing the version listed and on docker-compose change mysql image to mysql:8.0. Runs as is)

Endpoints:
GET /health 

A1 GET /terminals  #returns a list of terminals
A2 GET /terminals/<tid> #returns the details of a terminal with the given tid
A3 GET /terminals/flagged #returns a list of flaged terminals
A4 POST /terminals/<tid>/flag #flags a terminal
A4 POST /terminals/<tid>/unflag #unflags a terminal
A5 POST /terminals/<tid>/decommission #marks an existing terminal for decommission
A5 GET /terminals/decommissioned #returns a list if decommissioned terminals

B1 GET /templates #returns a list of templates
B2 GET /templates/<id> #returns the details of a template with the given id
B3 POST /terminals/from-template #creates a terminal from a given template 

D1 GET /statistics/by-hardware #filters terminals by hardware
D2 GET /statistics/by-state #filters terminals by enabled/disables
D3 GET /statistics/by-hardware-family #filters by hardware family
D4 GET /statistics/idle-distribution #filters by recent activity

List of requirements:
(all are automatically downloaded when docker compose build runs)

flask
flask-sqlalchemy
pymysql
cryptography
redis
python-dotenv
numpy==1.26.4 (or latest)
pandas==2.1.4 (or latest)

Important Notes:

Redis caching allows costly and frequent requests to be done cheaply. Works even if Redis is down

With the docker compose schema and seed sql automatically run. To use change the seed values to your own. To test simply run.

The added columns on the DB are made automatically once you first run and running it again causes no problem.

Manual setup is minimized, setup docker and run.

Tasks pou den eginan:
- Unit tests (pytest) για τουλάχιστον 3 functions
- Αυτόματο cron script που καθαρίζει το `decommission_queue` κάθε βράδυ
  μέσα σε ξεχωριστό container (βλ. παρακάτω) 
  #cron as part of a docker image
=======
# Mellon-Bootcamp-final-assignment
>>>>>>> 5ba467ffa3835d4918c26eaf10c5c42b14addbae
