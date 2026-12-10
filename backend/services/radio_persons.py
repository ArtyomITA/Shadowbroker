"""Radio, T45: quando il nome di un titolare di licenza sembra quello di una persona fisica (Ofcom e ISED).

I registri nazionali hanno un campo cognome solo a volte (Ofcom) o mai (ISED): per il resto un nome di persona e' scritto come una
ragione sociale. La regola e' per FORMA del nome: due-quattro parole di sole lettere, o "Cognome, Nome", o una coppia ("Ken & Sue Atkin": tre-sei parole
con & o /), o un nome commerciale di persona ("X dba Y"), senza parole da ente (Ltd, Inc, City, Police...). E' una stima, in tutti e due i versi: una ditta con un nome da persona
("International Paper") e' nascosta anche lei, una persona scritta con una cifra o un recapito ("Roger Tremblay Box 282") resta elencata. Chi la usa
conta i nascosti a parte (`private_probable_hidden`) e lo dice. Stdlib."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

_LETTER = r"(?:[^\W\d_]|�)"  # �: il registro ISED ha gia' perso i caratteri accentati, resta una lettera di un nome
_NAME_WORD = re.compile(rf"{_LETTER}+(?:[-'.]{_LETTER}*)*\.?")
# parole che fanno di un nome un ente o una ditta (inglese e francese), senza accenti e senza punti ("Ltee", "LP")
_ORG_WORD = re.compile(
    r"\b(inc|incorporated|ltd|ltee|limited|limitee|corp|corporation|co|company|cie|llc|llp|lp|enr|enrg|senc|sec|ulc|gp|sa|sarl|plc|association|assoc|club|"
    r"society|societe|school|schools|academy|district|division|county|city|town|ville|village|municipality|municipalite|municipal|township|canton|rm|"
    r"region|regional|province|provincial|government|gouvernement|ministry|ministere|department|dept|commission|authority|board|council|conseil|"
    r"hospital|hopital|health|sante|services|service|group|groupe|enterprises|enterprise|industries|industrie|holdings|transport|transports|taxi|cab|"
    r"construction|farms|farm|ferme|fermes|ranch|resort|hotel|motel|church|eglise|university|universite|college|institute|foundation|fondation|"
    r"cooperative|coop|centre|center|park|power|electric|energy|hydro|gas|oil|mining|forest|forestry|lumber|police|fire|ambulance|rescue|emergency|"
    r"security|ski|golf|marina|airport|airline|airlines|railway|rail|pipeline|nation|band|tribal|crown|canada|canadian|library|bibliotheque|public|"
    r"partnership|consulting|resources|operations|electrification|healthcare|trucking|towing|excavating|contracting|contractors|paving|plumbing|"
    r"heating|roofing|landscaping|equipment|rentals|supply|supplies|sales|motors|auto|garage|store|market|foods|restaurant|pizza|bakery|brewery|"
    r"sons|fils|fund|trust|theatre|theater|museum|laboratories|studio|studios|media|radio|telecom|telecommunications|communications|wireless|network|"
    r"networks|systems|solutions|technologies|logistics|distribution|manufacturing|products|projects|properties|"
    r"regie|incendie|firefighting|firefighters|transit|polytechnic|polytechnique|reserve|response|program|programme|concrete|mix|redimix|aggregates|"
    r"asphalt|paper|potash|colony|hutterite|manor|complexe|plaza|casino|lines|brothers|bros|ventures|venture|joint|structures|moulding|seeds|grain|"
    r"fuels|fertilizers|safety|compliance|payable|rolling|pollution|abatement|historic|environmental|conservation|ymca|ywca|chu|chsld|ctr|"
    r"supervision|kennels|windows|doors|ziplines|heli|skiing|lamination|watchmen|tourism|recreation|exhibition|settlement|metis|metallics|"
    r"inspections|quarries|courts|zoo|administration|utilities|utility|mine|mines|water|waters|mrc|cegep|scolaire|portuaire|port|gallery|galleries|"
    r"mosque|masjid|islamic|islamia|islamiyyah|jamia|jamiyat|madrassa|madrasa|mission|muslim|jewish|christian|synagogue|cathedral|minster|hospice|infirmary|prison|"
    r"hatzola|shomrim|lifeboat|lifeguards|brigade|union|federation|assembly|agency|army|canals|waterways|household|football|lodge|theatres|playhouse|cinema|"
    r"festival|leisure|education|learning|community|scout|camp|campsite|farmers|farming|quarry|charter|shipping|coaches|aviation|hostel|congress|care|home|"
    r"research|electronics|chemicals|beverages|dairy|salads|constabulary|institution|ports|nhs|uk|gb|hmp|mbc|office|estate|estates|pastors|wildlife|opera|survey|"
    r"ferry|ferries|harbour|harbor|commissioners|commissioner|trustees|taxis|cars|horses|recycling|coastwatch|sailing|sailability|charity|developments|fibres|"
    r"fibers|facilities|management|maintenance|homes|student|students|retail|crime|operation|adventure|holidays|creative|wardens|arena|railways|airways|marine|"
    r"racing|hire|cleaning|a/s|i/s|k/s|associates|partners|partner|son|cattle|gravel|iron|metal|tool|die|machine|fabrication|welding|drilling|blasting|rigging|crane|truss|liquor|lotteries|affairs|inn|suites|revenue|customs|chapter|plastics|snowblowing|removal|harvesting|entertainment|sports|railroad|cable|telephone|archives|museums|commons|towns|metro|nursery|trees|meats|building|component|realty|bank|hotels|bbc|cyngor|comhairle|ysgol|coleg|academies|laboratory|processors|restaurants|cruises|aquadrome|maltings|europe|european|league|arts|international|global|royal|national|british|overseas|gmbh|ag|as|ab|oy|spa|srl|bv|sas|nv|cyf|cic|cio|toa|cabs|garden|gardens|hub|team|aquatic|"
    r"du|des|de|d(?=')|la|le|les|au|aux|en|sur|of|the|and|et|for)\b",  # le ultime: particelle di un nome di ente ("Surete du Quebec"), non di una persona
    re.I)
_SOLE_TRADER = re.compile(r"(?<!\w)(dba|d/b/a|obo|o/a|c/o|t/a)(?!\w)", re.I)  # "X dba Y", "X obo Y": una persona che opera sotto un nome
_FFFD = "�"
PERSON_RULE = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]  # versione della regola: chi ne conserva il risultato (indice ISED) la scrive e si rifa se cambia
_COUPLE = re.compile(r"\s*[&/]\s*")  # "Ken & Sue Atkin", "Dennis Prehn / Corey Prehn": due persone nello stesso nome


def _plain(text: str) -> str:
    """Senza accenti ne' punti (Ltee, L.P.); la lettera persa del file ISED conta come una e."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.replace(_FFFD, "e")) if not unicodedata.combining(c)).replace(".", "")


def looks_like_person(name: str) -> bool:
    """True se il nome del titolare ha la forma di quello di una persona: due-quattro parole di sole lettere, o "Cognome, Nome", o un nome
    commerciale di persona (dba, obo). Vedi l'intestazione per i limiti."""
    text = " ".join(name.split())
    if text in ("", "-"):
        return False
    plain = _plain(text)
    trade = _SOLE_TRADER.search(plain)
    if trade:  # "Nick Rilkoff dba Nick's Trucking" e' una persona; "Bonavista Energy Corporation o/a Tourmaline" una societa': conta quello che sta prima del segno
        before = plain[:trade.start()]
        return bool(before.strip()) and not _ORG_WORD.search(before) and not re.search(r"[\d&@()#]", before)
    if _ORG_WORD.search(plain) or text.count(",") > 1:  # cifre e simboli (& @ / ( ) #) cadono dopo: non sono lettere di un nome
        return False
    words = _COUPLE.sub(" ", text.replace(",", " ")).split()
    low, high = (3, 6) if _COUPLE.search(text) else (2, 4)  # una coppia ha almeno tre parole (due nomi e un cognome)
    return low <= len(words) <= high and all(_NAME_WORD.fullmatch(word) for word in words)
