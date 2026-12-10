"""radio_persons (T45): la regola di FORMA del nome che nasconde le licenze di probabili persone (Ofcom e ISED). Sono prove sulla regola;
i test di zona sono in test_radio_ofcom e test_radio_ised."""

import hashlib
from pathlib import Path

import pytest

from services import radio_persons
from services.radio_persons import looks_like_person


@pytest.mark.parametrize("name", [
    "David Hingley", "Iftikhar Amin", "Jackie Moores", "Rashid Khan", "Salman Mahmood",  # i primi nomi del file Ofcom vero che uscivano in `operator`
    "Nazmul Islam Choudhury", "Peter Edward Frost-Pennington", "G D Coussens", "C.R. Quested", "Paquet, Denis", "BLOUIN-DEMERS, GABRIEL",
    "�ric Boisvert", "Mark Tyndal T/A Horseupcleuch", "DOUGLAS ALLAN PERRY DBA WRANGLER MILLWRIGHTING", "MARTIN KNUTSON OBO TATRA VENTURES LTD",
    "Joel & Crystal Rorquist", "KEN & SUE ATKIN", "Brent/Delphine Loewen", "DENNIS PREHN / COREY PREHN", "D&L NIEBOER", "Stan Englot & Cody Englot",
    "Dave & Dale & Don & Dan & Bob Foster",  # una coppia (due o piu' nomi con & o /) e' una famiglia: nascosta
    "Mercer Celgar", "H&R Block",  # limite dichiarato: una ditta con un nome da persona e' nascosta anche lei
])
def test_a_name_with_the_shape_of_a_person(name):
    assert looks_like_person(name) is True


@pytest.mark.parametrize("name", [
    "Lancashire Constabulary", "Associated British Ports", "Royal National Lifeboat Institution", "National Coastwatch Institution",
    "Belfast Harbour Commissioners", "Ashton Central Mosque", "Masjid Al-Amin", "Met Office", "Tampnet As", "Dundee Ice Arena", "NHS Tayside", "Ordnance Survey",
    "Acme Taxis Limited", "Telco Plc", "Port Authority", "Thames Valley Police", "Regina Public Library", "Ontario Provincial Police", "City of Toronto",
    "Hydro One", "1234 Ontario Ltd.", "Smith & Sons", "Bonavista Energy Corporation O/A Tourmaline Oil", "LNG CANADA c/o Shell Canada Limited",
    "Kruger Kamloops Pulp L.P.", "Barrette-Chapais Ltée", "CARGILL LIMITÉE", "Municipalit� de Blue Sea", "Régie incendie Bellechasse-Sud",
    "Sûreté du Québec", "Soci�t� Bell", "Smith 123", "Lockhart, Porter, LM", "Arqiva", "Madonna", "A B C D E", "", "-",
    "Standard Chartered Bank", "IMPERIAL HOTELS", "MTV Europe", "Royal Overseas League", "Summerhall Arts", "BBC Scotland", "Cyngor Sir Ceredigion",
    "Ysgol Garth Olwg", "Coleg Cambria", "South Pennine Academies", "Rutherford Appleton Laboratory", "ANGLO BEEF PROCESSORS", "Levy Restaurants",
    "Windermere Lake Cruises", "Billing Aquadrome", "SNAPE MALTINGS", "Comhairle nan Eilean Siar", "Bnp Paribas Global",
    "Ken & Sue", "Dave & Dale & Don & Dan & Bob & Sue Foster",  # una coppia ha almeno tre parole e al piu' sei
    "Orca Sand & Gravel", "Logan Iron & Metal", "Murray & Associates", "Stanley Bell & Son", "HM Revenue & Customs", "Tyne & Wear Archives & Museums",
    "Country Meats & Snowblowing", "TS Tech A/S", "DFDS A/S", "Hampton Inn & Suites",
    "Maple Inn", "Smith Jones Associates",  # una parola da ditta basta anche in un nome corto
    "dba Wrangler Milling", "T/A Horseupcleuch", "Smith & Jones dba Foo Bar", "1234 Ontario dba Taxi",  # con "dba" decide la parte prima: vuota, con & o con cifre non e' una persona
    "Roger Tremblay Box 282", "Dwight Foster RR#2",  # limite dichiarato: una persona con un recapito o una cifra nel nome resta elencata
])
def test_a_name_that_is_not_the_shape_of_a_person(name):
    assert looks_like_person(name) is False


def test_the_rule_version_follows_the_source_of_the_rule():
    # chi tiene il risultato della regola (l'indice ISED) scrive questa versione e si rifa quando cambia: deve cambiare con il file
    assert radio_persons.PERSON_RULE == hashlib.sha256(Path(radio_persons.__file__).read_bytes()).hexdigest()[:12]
    assert len(radio_persons.PERSON_RULE) == 12
