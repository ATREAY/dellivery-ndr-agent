"""Phrasings from a held-out set the rules were not first written against (Hindi, Tamil, Hinglish)."""
from datetime import date

import pytest

from app.address import parse_address
from app.dates import parse_day
from app.nlu import is_stop, parse

MON = date(2026, 12, 21)


@pytest.mark.parametrize("text,offset", [
    ("तीन दिन बाद भेजना", 3),
    ("மூணு நாள் கழிச்சு அனுப்புங்க", 3),
    ("நாளைக்கு முடியாது, நாளன்னைக்கு காலை அனுப்புங்க", 2),
    ("parso ke baad", 3),
])
def test_relative_days(text, offset):
    assert (parse_day(text, MON) - MON).days == offset


@pytest.mark.parametrize("text", ["जी", "हां", "ஆமா", "ஆமாம்", "👍", "haan ji kar do"])
def test_affirm_in_indic_scripts(text):
    assert parse(text, MON).affirm


@pytest.mark.parametrize("text", ["मुझे मैसेज भेजना बंद करो", "stop pannunga, இனிமே message வேண்டாம்"])
def test_stop_in_hindi_and_tamil(text):
    assert is_stop(text)


@pytest.mark.parametrize("text,flag", [
    ("तुम लोग बेवकूफ हो", "abuse"),
    ("डिलीवरी फ्री करो", "price_ask"),
    ("फोनपे से कर दूंगा", "prepaid"),
    ("பணம் ரெடியா இல்ல sir, online-ல கட்டிடறேன்", "prepaid"),
    ("गलती से ऑर्डर हो गया था, कृपया रिटर्न कर दें", "dont_want"),
    ("cash ka jhanjhat nahi chahiye, paytm se", "prepaid"),
])
def test_intent_flags(text, flag):
    assert getattr(parse(text, MON), flag)


def test_paying_online_is_not_a_return():
    assert not parse("cash ka jhanjhat nahi chahiye, paytm se", MON).dont_want


def test_time_in_hindi_is_not_an_address():
    assert not parse("कल 11 बजे तक आ जाना", MON).has_address_info


@pytest.mark.parametrize("text,landmark", [
    ("प्लॉट 9, राम विहार कॉलोनी, देहरादून 248001, नज़दीक घंटाघर", "घंटाघर"),
    ("27, Gandhi Road, Vellore 632004, CMC hospital கிட்ட", "CMC hospital"),
    ("12 MG Road, nagpur 440015 landmark near hp petrol pump", "hp petrol pump"),
])
def test_landmark_forms(text, landmark):
    a = parse_address(text, None)
    assert a["landmark"] == landmark and a["pincode"] and landmark not in a["line1"]


def test_city_is_not_kept_in_line1():
    a = parse_address("मकान नंबर 32, गांधी नगर, भोपाल, सरस्वती स्कूल के पास, 462036", None)
    assert a["line1"] == "मकान नंबर 32, गांधी नगर"


def test_bare_bad_pincode_is_still_seen_as_a_pincode():
    a = parse_address("Flat 302, Shanti Apartments, Sector 21, 40002", None, strict=True)
    assert "40002" not in a["line1"]


def test_city_named_by_customer_is_kept_separately():
    a = parse_address("27, Gandhi Road, Vellore 632004, CMC hospital கிட்ட", "Mumbai")
    assert a["city"] == "Vellore" and a["line1"] == "27, Gandhi Road"


def test_english_yes_keeps_tamil_conversation_in_tamil(start, fake):
    import re
    _, _, awb, say = start("ADDRESS_ISSUE", "ta")
    r = say("27, Gandhi Road, Vellore 632004, CMC hospital கிட்ட")
    assert "Vellore" in r[0]
    r = say("yes correct")
    assert re.search(r"[\u0B80-\u0BFF]", r[0])
    assert fake.ships[awb]["address"]["city"] == "Vellore"


@pytest.mark.parametrize("text,offset,slot", [
    ("pls deliver on 24th dec, any time after 5", 3, "evening"),
    ("I'm travelling till tomorrow, back on the 23rd. Deliver that day around 11 am", 2, "morning"),
    ("mujhe 23 tarikh ko chahiye, subah 9-12 wala slot", 2, "morning"),
    ("आज शाम 6 से 7 बजे के बीच आ जाइए", 0, "evening"),
    ("24 तारीख को सुबह 11 बजे भेजिए", 3, "morning"),
    ("tmrw morning, I'll keep 1499 ready", 1, "morning"),
    ("sorry phone switch off tha. budhwar ko evening me bhejna", 2, "evening"),
    ("paise abhi ready nahi hai, salary kal aayegi. thursday ko 11 baje bhej dena", 3, "morning"),
])
def test_dates_times_and_amounts_are_not_addresses(text, offset, slot):
    p = parse(text, MON, "Mumbai")
    assert not p.has_address_info
    assert (p.day - MON).days == offset and p.slot == slot


@pytest.mark.parametrize("text,line1,landmark", [
    ("B-27 Lajpat Nagar 2, New Delhi 110024, near Central Market", "B-27 Lajpat Nagar 2", "Central Market"),
    ("H.No 7, MIG Colony, Arera Colony, Bhopal 462016 near Bittan Market", "H.No 7, MIG Colony, Arera Colony", "Bittan Market"),
    ("मकान 12, गली 4, करोल बाग, नई दिल्ली 110005, अजमल खान पार्क के पास", "मकान 12, गली 4, करोल बाग", "अजमल खान पार्क"),
])
def test_multiword_city_and_landmark_after_pincode(text, line1, landmark):
    a = parse_address(text, "Mumbai")
    assert a["line1"] == line1 and a["landmark"] == landmark


@pytest.mark.parametrize("text,offset,slot", [
    ("naalaiku saayangalam anupunga", 1, "evening"),
    ("cash ready illa, nalanniku saayangalam 6 manikku vaanga", 2, "evening"),
    ("nalaiku kaalaila 10 manikku", 1, "morning"),
    ("phone silent la irundhuchu sorry. naalaiku lunch apram anupunga", 1, "afternoon"),
    ("naalaiku kaalai... illa illa, budhan kizhamai madhiyam", 2, "afternoon"),
])
def test_tanglish_schedule(text, offset, slot):
    p = parse(text, MON)
    assert p.lang == "ta" and (p.day - MON).days == offset and p.slot == slot


@pytest.mark.parametrize("text,flag", [
    ("online link anupunga, pay pannidren", "prepaid"),
    ("enaku idhu vendam pa, cancel pannunga", "dont_want"),
    ("vendam, thirupi anupunga", "dont_want"),
    ("message anupadheenga", "stop"),
    ("seri", "affirm"),
])
def test_tanglish_intents(text, flag):
    assert getattr(parse(text, MON), flag)


@pytest.mark.parametrize("text,offset,slot", [
    ("kal subah... nahi nahi, budhvaar ko shaam ko", 2, "evening"),
    ("मैं कल सुबह... नहीं, बुधवार दोपहर को घर पे रहूँगा", 2, "afternoon"),
    ("tomorrow morning, no wait, thursday evening", 3, "evening"),
    ("tomorrow evening, no problem", 1, "evening"),
])
def test_self_correction_uses_the_final_choice(text, offset, slot):
    p = parse(text, MON)
    assert (p.day - MON).days == offset and p.slot == slot


def test_rejected_pincode_is_dropped():
    a = parse_address("pincode 600020 nu podunga, 600028 illa. address No 41, 2nd Main Road, Adyar, Chennai. "
                      "Adyar depot pakkathula", "Chennai")
    assert a["pincode"] == "600020" and a["line1"] == "No 41, 2nd Main Road, Adyar" and a["landmark"] == "Adyar depot"


@pytest.mark.parametrize("text", ["नालायक कंपनी, बदतमीज़ लोग", "muttaal company", "gadhe ho tum sab"])
def test_more_abuse(text):
    assert parse(text, MON).abuse
