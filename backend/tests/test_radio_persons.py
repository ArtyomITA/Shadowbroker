"""radio_persons (T45): la regola di FORMA del nome che nasconde le licenze di probabili persone (Ofcom e ISED). Sono prove sulla regola;
i test di zona sono in test_radio_ofcom e test_radio_ised."""

import pytest

from services.radio_persons import looks_like_person


@pytest.mark.parametrize("name", [
    "David Hingley", "Iftikhar Amin", "Jackie Moores", "Rashid Khan", "Salman Mahmood",  # i primi nomi del file Ofcom vero che uscivano in `operator`
    "Nazmul Islam Choudhury", "Peter Edward Frost-Pennington", "G D Coussens", "C.R. Quested", "Paquet, Denis", "BLOUIN-DEMERS, GABRIEL",
    "�ric Boisvert", "Mark Tyndal T/A Horseupcleuch", "DOUGLAS ALLAN PERRY DBA WRANGLER MILLWRIGHTING", "MARTIN KNUTSON OBO TATRA VENTURES LTD",
    "Mercer Celgar",  # limite dichiarato: una ditta con un nome da persona e' nascosta anche lei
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
    "Joel & Crystal Rorquist",  # limite dichiarato: una persona scritta come una ditta (due nomi con &) resta elencata
])
def test_a_name_that_is_not_the_shape_of_a_person(name):
    assert looks_like_person(name) is False
