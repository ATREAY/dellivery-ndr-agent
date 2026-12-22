"""Every customer-facing sentence, in English, Hinglish, Hindi (Devanagari) and Tamil script.

The bot never sends LLM-generated text. Replies are reviewed templates, so a reply can't promise
a refund, invent a date, or leak another customer's data. safety.py double-checks the output anyway.
"""
from datetime import date

LANGS = ("en", "hinglish", "hi", "ta")

WEEKDAY = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hinglish": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTH = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hinglish": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்",
           "நவம்பர்", "டிசம்பர்"],
}
SLOT = {
    "en": {"morning": "morning (9 AM–12 PM)", "afternoon": "afternoon (12–4 PM)", "evening": "evening (4–8 PM)"},
    "hinglish": {"morning": "subah (9–12 baje)", "afternoon": "dopahar (12–4 baje)", "evening": "shaam (4–8 baje)"},
    "hi": {"morning": "सुबह (9–12 बजे)", "afternoon": "दोपहर (12–4 बजे)", "evening": "शाम (4–8 बजे)"},
    "ta": {"morning": "காலை (9–12 மணி)", "afternoon": "மதியம் (12–4 மணி)", "evening": "மாலை (4–8 மணி)"},
}
REMARK = {
    "Phone switched off, no answer at door": {
        "hi": "फ़ोन बंद था, दरवाज़े पर कोई नहीं मिला", "ta": "போன் அணைக்கப்பட்டிருந்தது, வீட்டில் யாரும் இல்லை",
        "hinglish": "phone band tha, ghar pe koi nahi mila"},
    "Pincode mismatch": {"hi": "पिनकोड मेल नहीं खाता", "ta": "பின்கோடு பொருந்தவில்லை", "hinglish": "pincode match nahi hua"},
    "Address incomplete, house number missing": {
        "hi": "पता अधूरा है, मकान नंबर नहीं है", "ta": "முகவரி முழுமையாக இல்லை, வீட்டு எண் இல்லை",
        "hinglish": "address adhoora hai, house number nahi hai"},
    "Could not locate, landmark needed": {
        "hi": "पता नहीं मिला, लैंडमार्क चाहिए", "ta": "இடத்தைக் கண்டுபிடிக்க முடியவில்லை, அடையாளம் தேவை",
        "hinglish": "location nahi mili, landmark chahiye"},
}

T: dict[str, dict[str, str]] = {
    "greet_friendly": {"en": "Hi {name}! ", "hinglish": "Namaste {name} ji! ", "hi": "नमस्ते {name} जी! ",
                       "ta": "வணக்கம் {name}! "},
    "greet_formal": {"en": "Dear {name}, ", "hinglish": "Namaste {name} ji, ", "hi": "नमस्ते {name} जी, ",
                     "ta": "வணக்கம் {name}, "},
    "intro": {
        "en": "This is Dellivery about your {brand} order ({item}, cash on delivery ₹{amount}). ",
        "hinglish": "Dellivery se baat kar rahe hain, aapke {brand} order ({item}, COD ₹{amount}) ke baare mein. ",
        "hi": "हम Dellivery से आपके {brand} ऑर्डर ({item}, कैश ऑन डिलीवरी ₹{amount}) के बारे में बात कर रहे हैं। ",
        "ta": "Dellivery-இலிருந்து உங்கள் {brand} ஆர்டர் ({item}, டெலிவரியின் போது பணம் ₹{amount}) பற்றி தொடர்பு கொள்கிறோம். ",
    },
    "why_CUSTOMER_NOT_REACHABLE": {
        "en": "Our courier couldn't reach you today. ",
        "hinglish": "Hamara courier aaj aap tak nahi pahunch paaya. ",
        "hi": "हमारा कूरियर आज आप तक नहीं पहुँच पाया। ",
        "ta": "எங்கள் கூரியர் இன்று உங்களைத் தொடர்பு கொள்ள முடியவில்லை. ",
    },
    "why_FUTURE_DELIVERY_REQUESTED": {
        "en": "You asked our courier to come later. ",
        "hinglish": "Aapne courier ko baad mein aane ko kaha tha. ",
        "hi": "आपने कूरियर को बाद में आने को कहा था। ",
        "ta": "பின்னர் டெலிவரி செய்யும்படி கூரியரிடம் கேட்டிருந்தீர்கள். ",
    },
    "why_ADDRESS_ISSUE": {
        "en": "Our courier couldn't find your address ({remark}). ",
        "hinglish": "Hamare courier ko aapka address nahi mila ({remark}). ",
        "hi": "हमारे कूरियर को आपका पता नहीं मिला ({remark})। ",
        "ta": "எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை ({remark}). ",
    },
    "why_COD_NOT_READY": {
        "en": "The cash payment couldn't be completed at the door. ",
        "hinglish": "Delivery ke time cash payment nahi ho paaya. ",
        "hi": "डिलीवरी के समय नकद भुगतान नहीं हो पाया। ",
        "ta": "டெலிவரியின் போது பணம் செலுத்த முடியவில்லை. ",
    },
    "why_CUSTOMER_REFUSED": {
        "en": "Our courier noted that the delivery was refused. ",
        "hinglish": "Courier ne note kiya ki delivery mana kar di gayi. ",
        "hi": "कूरियर के अनुसार डिलीवरी लेने से मना किया गया। ",
        "ta": "டெலிவரி மறுக்கப்பட்டதாக எங்கள் கூரியர் குறிப்பிட்டுள்ளார். ",
    },
    "footer": {
        "en": "\n(Reply STOP to stop these messages.)",
        "hinglish": "\n(Messages band karne ke liye STOP likhein.)",
        "hi": "\n(संदेश बंद करने के लिए STOP लिखें।)",
        "ta": "\n(செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்.)",
    },
    # ---- questions ----
    "ask_schedule": {
        "en": "Which day and time suit you? We can deliver on {days}: morning (9 AM–12 PM), afternoon (12–4 PM) or evening (4–8 PM).",
        "hinglish": "Aapke liye kaunsa din aur time theek rahega? Hum {days} ko deliver kar sakte hain: subah (9–12), dopahar (12–4) ya shaam (4–8).",
        "hi": "आपके लिए कौन-सा दिन और समय ठीक रहेगा? हम {days} को डिलीवर कर सकते हैं: सुबह (9–12), दोपहर (12–4) या शाम (4–8)।",
        "ta": "எந்த நாள், எந்த நேரம் உங்களுக்கு வசதி? {days} அன்று டெலிவரி செய்யலாம்: காலை (9–12), மதியம் (12–4) அல்லது மாலை (4–8).",
    },
    "ask_day": {
        "en": "Which day suits you? We can deliver on {days}.",
        "hinglish": "Kaunsa din theek rahega? Hum {days} ko deliver kar sakte hain.",
        "hi": "कौन-सा दिन ठीक रहेगा? हम {days} को डिलीवर कर सकते हैं।",
        "ta": "எந்த நாள் வசதி? {days} அன்று டெலிவரி செய்யலாம்.",
    },
    "ask_slot": {
        "en": "What time on {day}: morning (9 AM–12 PM), afternoon (12–4 PM) or evening (4–8 PM)?",
        "hinglish": "{day} ko kis time: subah (9–12), dopahar (12–4) ya shaam (4–8)?",
        "hi": "{day} को किस समय: सुबह (9–12), दोपहर (12–4) या शाम (4–8)?",
        "ta": "{day} அன்று எந்த நேரம்: காலை (9–12), மதியம் (12–4) அல்லது மாலை (4–8)?",
    },
    "bad_date_sunday": {
        "en": "Sorry, we don't deliver on Sundays. ",
        "hinglish": "Sorry, Sunday ko delivery nahi hoti. ",
        "hi": "माफ़ कीजिए, रविवार को डिलीवरी नहीं होती। ",
        "ta": "மன்னிக்கவும், ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. ",
    },
    "bad_date_too_far": {
        "en": "Sorry, we can only re-deliver within the next 3 days. ",
        "hinglish": "Sorry, hum sirf agle 3 din ke andar dobara deliver kar sakte hain. ",
        "hi": "माफ़ कीजिए, हम सिर्फ़ अगले 3 दिनों के अंदर दोबारा डिलीवर कर सकते हैं। ",
        "ta": "மன்னிக்கவும், அடுத்த 3 நாட்களுக்குள் மட்டுமே மீண்டும் டெலிவரி செய்ய முடியும். ",
    },
    "bad_date_past": {
        "en": "That date has already passed. ",
        "hinglish": "Woh date nikal chuki hai. ",
        "hi": "वह तारीख़ निकल चुकी है। ",
        "ta": "அந்த தேதி ஏற்கனவே கடந்துவிட்டது. ",
    },
    "bad_date_slot_passed": {
        "en": "Today's {slot} slot is already over. ",
        "hinglish": "Aaj ka {slot} slot nikal chuka hai. ",
        "hi": "आज का {slot} का समय निकल चुका है। ",
        "ta": "இன்றைய {slot} நேரம் முடிந்துவிட்டது. ",
    },
    "confirm_reattempt": {
        "en": "To confirm: re-delivery on {day}, {slot}. Shall I book it? Reply YES to confirm, or tell me what to change.",
        "hinglish": "Confirm kar dein: dobara delivery {day}, {slot}. Book kar doon? Haan likhein, ya batayein kya badalna hai.",
        "hi": "पुष्टि करें: दोबारा डिलीवरी {day}, {slot}। क्या मैं बुक कर दूँ? \"हाँ\" लिखें, या बताएँ क्या बदलना है।",
        "ta": "உறுதிப்படுத்துகிறேன்: மீண்டும் டெலிவரி {day}, {slot}. புக் செய்யட்டுமா? \"ஆம்\" என்று பதில் அனுப்புங்கள், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "done_reattempt": {
        "en": "Done! Your delivery is booked for {day}, {slot}. Please keep ₹{amount} ready. Thank you!",
        "hinglish": "Ho gaya! Aapki delivery {day}, {slot} ke liye book hai. ₹{amount} ready rakhiye. Dhanyavaad!",
        "hi": "हो गया! आपकी डिलीवरी {day}, {slot} के लिए बुक है। कृपया ₹{amount} तैयार रखें। धन्यवाद!",
        "ta": "முடிந்தது! உங்கள் டெலிவரி {day}, {slot} அன்று புக் செய்யப்பட்டது. ₹{amount} தயாராக வைத்திருங்கள். நன்றி!",
    },
    "ask_address_full": {
        "en": "Please send your full address with house/flat number, a nearby landmark and the 6-digit pincode.",
        "hinglish": "Kripya apna poora address bhejiye: ghar/flat number, paas ka landmark aur 6 digit pincode.",
        "hi": "कृपया अपना पूरा पता भेजें: मकान/फ़्लैट नंबर, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड।",
        "ta": "வீட்டு/பிளாட் எண், அருகிலுள்ள அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடுடன் முழு முகவரியை அனுப்புங்கள்.",
    },
    "ask_house": {
        "en": "Please send the address with the house/flat number.",
        "hinglish": "Kripya ghar/flat number ke saath address bhejiye.",
        "hi": "कृपया मकान/फ़्लैट नंबर के साथ पता भेजें।",
        "ta": "வீட்டு/பிளாட் எண்ணுடன் முகவரியை அனுப்புங்கள்.",
    },
    "ask_pincode": {
        "en": "Please share the 6-digit pincode.",
        "hinglish": "Kripya 6 digit pincode bhejiye.",
        "hi": "कृपया 6 अंकों का पिनकोड भेजें।",
        "ta": "6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "bad_pincode": {
        "en": "The pincode {pin} doesn't look right. Please send the correct 6-digit pincode.",
        "hinglish": "Pincode {pin} sahi nahi lag raha. Kripya sahi 6 digit pincode bhejiye.",
        "hi": "पिनकोड {pin} सही नहीं लग रहा। कृपया सही 6 अंकों का पिनकोड भेजें।",
        "ta": "பின்கோடு {pin} சரியாக இல்லை. சரியான 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "pin_not_serviceable": {
        "en": "Sorry, we don't deliver to pincode {pin} yet. Please check the pincode and send it again.",
        "hinglish": "Sorry, pincode {pin} par abhi delivery nahi hoti. Pincode check karke dobara bhejiye.",
        "hi": "माफ़ कीजिए, पिनकोड {pin} पर अभी डिलीवरी नहीं होती। कृपया पिनकोड जाँचकर दोबारा भेजें।",
        "ta": "மன்னிக்கவும், பின்கோடு {pin}-க்கு தற்போது டெலிவரி இல்லை. பின்கோடை சரிபார்த்து மீண்டும் அனுப்புங்கள்.",
    },
    "ask_landmark": {
        "en": "Thanks! Is there a landmark near your home (a shop, temple, school…)?",
        "hinglish": "Shukriya! Ghar ke paas koi landmark hai (dukaan, mandir, school…)?",
        "hi": "धन्यवाद! घर के पास कोई लैंडमार्क है (दुकान, मंदिर, स्कूल…)?",
        "ta": "நன்றி! உங்கள் வீட்டுக்கு அருகில் ஏதாவது அடையாளம் உள்ளதா (கடை, கோயில், பள்ளி…)?",
    },
    "confirm_address": {
        "en": "To confirm, the new address is: {line1}, landmark: {landmark}, {city} - {pincode}. Is that correct? Reply YES to confirm.",
        "hinglish": "Confirm kar dein, naya address: {line1}, landmark: {landmark}, {city} - {pincode}. Kya yeh sahi hai? Haan likhein.",
        "hi": "पुष्टि करें, नया पता: {line1}, लैंडमार्क: {landmark}, {city} - {pincode}। क्या यह सही है? \"हाँ\" लिखें।",
        "ta": "உறுதிப்படுத்துகிறேன், புதிய முகவரி: {line1}, அடையாளம்: {landmark}, {city} - {pincode}. இது சரியா? \"ஆம்\" என்று அனுப்புங்கள்.",
    },
    "done_address": {
        "en": "Your address is updated. The courier will use it on the next delivery run. Thank you!",
        "hinglish": "Aapka address update ho gaya. Courier agli delivery mein isi address par aayega. Dhanyavaad!",
        "hi": "आपका पता अपडेट हो गया। कूरियर अगली डिलीवरी में इसी पते पर आएगा। धन्यवाद!",
        "ta": "உங்கள் முகவரி புதுப்பிக்கப்பட்டது. அடுத்த டெலிவரியில் கூரியர் இந்த முகவரிக்கு வருவார். நன்றி!",
    },
    "ask_cod_choice": {
        "en": "Would you like to pay online instead (we'll send a secure payment link), or should we come again on another day?",
        "hinglish": "Kya aap online pay karna chahenge (hum secure payment link bhejenge), ya hum kisi aur din dobara aayein?",
        "hi": "क्या आप ऑनलाइन भुगतान करना चाहेंगे (हम सुरक्षित पेमेंट लिंक भेजेंगे), या हम किसी और दिन दोबारा आएँ?",
        "ta": "ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா (பாதுகாப்பான பேமெண்ட் லிங்க் அனுப்புவோம்), அல்லது வேறு ஒரு நாளில் மீண்டும் வரலாமா?",
    },
    "confirm_prepaid": {
        "en": "I'll switch this order (₹{amount}) to online payment and send you a payment link. Shall I go ahead? Reply YES to confirm.",
        "hinglish": "Main is order (₹{amount}) ko online payment mein badal kar payment link bhej doon? Haan likhein.",
        "hi": "क्या मैं इस ऑर्डर (₹{amount}) को ऑनलाइन भुगतान में बदलकर पेमेंट लिंक भेज दूँ? \"हाँ\" लिखें।",
        "ta": "இந்த ஆர்டரை (₹{amount}) ஆன்லைன் பேமெண்ட்டுக்கு மாற்றி பேமெண்ட் லிங்க் அனுப்பட்டுமா? \"ஆம்\" என்று அனுப்புங்கள்.",
    },
    "done_prepaid": {
        "en": "Done! Please pay using this link: {link}. The courier will deliver once the payment is complete.",
        "hinglish": "Ho gaya! Is link se payment kijiye: {link}. Payment hote hi courier deliver karega.",
        "hi": "हो गया! इस लिंक से भुगतान करें: {link}। भुगतान होते ही कूरियर डिलीवर करेगा।",
        "ta": "முடிந்தது! இந்த லிங்க் மூலம் பணம் செலுத்துங்கள்: {link}. பணம் செலுத்தியதும் கூரியர் டெலிவரி செய்வார்.",
    },
    "ask_refused": {
        "en": "Could you tell us what happened? If you'd still like the order, we can deliver it again. If not, we'll return it to the seller.",
        "hinglish": "Kya hua tha, batayenge? Agar order abhi bhi chahiye toh hum dobara deliver kar denge, warna seller ko wapas bhej denge.",
        "hi": "क्या हुआ था, बताएँगे? अगर ऑर्डर अब भी चाहिए तो हम दोबारा डिलीवर कर देंगे, नहीं तो सेलर को वापस भेज देंगे।",
        "ta": "என்ன நடந்தது என்று சொல்ல முடியுமா? ஆர்டர் இன்னும் வேண்டுமென்றால் மீண்டும் டெலிவரி செய்வோம்; இல்லையென்றால் விற்பனையாளருக்குத் திருப்பி அனுப்புவோம்.",
    },
    "verify_not_ordered": {
        "en": "This is a {brand} order ({item}, ₹{amount}) for your address. Sometimes a family member places the order. If you still don't want it, reply YES and we'll return it to the seller.",
        "hinglish": "Yeh aapke address ka {brand} order hai ({item}, ₹{amount}). Kabhi kabhi ghar ka koi aur order kar deta hai. Agar phir bhi nahi chahiye, toh Haan likhein, hum seller ko wapas bhej denge.",
        "hi": "यह आपके पते का {brand} ऑर्डर है ({item}, ₹{amount})। कभी-कभी परिवार का कोई सदस्य ऑर्डर कर देता है। अगर फिर भी नहीं चाहिए, तो \"हाँ\" लिखें, हम इसे सेलर को वापस भेज देंगे।",
        "ta": "இது உங்கள் முகவரிக்கான {brand} ஆர்டர் ({item}, ₹{amount}). சில நேரங்களில் குடும்பத்தில் யாராவது ஆர்டர் செய்திருக்கலாம். இருந்தாலும் வேண்டாம் என்றால் \"ஆம்\" என்று அனுப்புங்கள், விற்பனையாளருக்குத் திருப்பி அனுப்புவோம்.",
    },
    "confirm_rto": {
        "en": "Understood. Shall we return this {brand} order to the seller? Reply YES to confirm. If you'd rather receive it, just tell me a day and time.",
        "hinglish": "Samajh gaye. Kya hum yeh {brand} order seller ko wapas bhej dein? Haan likhein. Agar order lena hai toh din aur time bata dijiye.",
        "hi": "समझ गए। क्या हम यह {brand} ऑर्डर सेलर को वापस भेज दें? \"हाँ\" लिखें। अगर ऑर्डर लेना है तो दिन और समय बता दीजिए।",
        "ta": "புரிகிறது. இந்த {brand} ஆர்டரை விற்பனையாளருக்குத் திருப்பி அனுப்பட்டுமா? \"ஆம்\" என்று உறுதிப்படுத்துங்கள். பெற விரும்பினால் ஒரு நாளும் நேரமும் சொல்லுங்கள்.",
    },
    "done_rto": {
        "en": "Okay, the order will be returned to the seller. Thank you for letting us know.",
        "hinglish": "Theek hai, order seller ko wapas bhej diya jayega. Batane ke liye dhanyavaad.",
        "hi": "ठीक है, ऑर्डर सेलर को वापस भेज दिया जाएगा। बताने के लिए धन्यवाद।",
        "ta": "சரி, ஆர்டர் விற்பனையாளருக்குத் திருப்பி அனுப்பப்படும். தெரிவித்ததற்கு நன்றி.",
    },
    "no_promise": {
        "en": "I'm sorry, I can't change the price or add anything extra to this order. I can arrange another delivery attempt{prepaid_opt}, or return it to the seller if you don't want it. What would you like?",
        "hinglish": "Maaf kijiye, main order ki price badal nahi sakta ya kuch extra nahi de sakta. Main dobara delivery arrange kar sakta hoon{prepaid_opt}, ya agar nahi chahiye toh seller ko wapas bhej sakte hain. Aap kya chahenge?",
        "hi": "माफ़ कीजिए, मैं ऑर्डर की कीमत नहीं बदल सकता और कुछ अतिरिक्त नहीं दे सकता। मैं दोबारा डिलीवरी करवा सकता हूँ{prepaid_opt}, या अगर नहीं चाहिए तो सेलर को वापस भेज सकते हैं। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், ஆர்டரின் விலையை மாற்றவோ கூடுதலாக எதுவும் தரவோ என்னால் முடியாது. மீண்டும் டெலிவரி ஏற்பாடு செய்யலாம்{prepaid_opt}, அல்லது வேண்டாம் என்றால் விற்பனையாளருக்குத் திருப்பி அனுப்பலாம். எதை விரும்புகிறீர்கள்?",
    },
    "prepaid_opt": {
        "en": ", switch you to online payment", "hinglish": ", online payment pe switch kar sakte hain",
        "hi": ", ऑनलाइन भुगतान में बदल सकते हैं", "ta": ", ஆன்லைன் பேமெண்ட்டுக்கு மாற்றலாம்",
    },
    "redirect": {
        "en": "Sorry, I can only help with your {brand} delivery. ",
        "hinglish": "Sorry, main sirf aapki {brand} delivery mein madad kar sakta hoon. ",
        "hi": "माफ़ कीजिए, मैं सिर्फ़ आपकी {brand} डिलीवरी में मदद कर सकता हूँ। ",
        "ta": "மன்னிக்கவும், உங்கள் {brand} டெலிவரி பற்றி மட்டுமே என்னால் உதவ முடியும். ",
    },
    "unclear": {
        "en": "Sorry, I didn't quite get that. ",
        "hinglish": "Sorry, main samjha nahi. ",
        "hi": "माफ़ कीजिए, मैं समझ नहीं पाया। ",
        "ta": "மன்னிக்கவும், எனக்குப் புரியவில்லை. ",
    },
    "bot_answer": {
        "en": "I'm Dellivery's automated delivery assistant. You can ask for a person at any time. ",
        "hinglish": "Main Dellivery ka automated delivery assistant hoon. Aap kabhi bhi kisi insaan se baat karne ko keh sakte hain. ",
        "hi": "मैं Dellivery का ऑटोमेटेड डिलीवरी असिस्टेंट हूँ। आप कभी भी किसी व्यक्ति से बात करने को कह सकते हैं। ",
        "ta": "நான் Dellivery-யின் தானியங்கி டெலிவரி உதவியாளர். எப்போது வேண்டுமானாலும் ஒரு நபரிடம் பேசக் கேட்கலாம். ",
    },
    "handoff": {
        "en": "Sure, I'm passing this to our delivery support team. Someone will reply here shortly.",
        "hinglish": "Zaroor, main aapko hamari delivery support team se jod raha hoon. Jaldi hi koi yahan reply karega.",
        "hi": "ज़रूर, मैं आपको हमारी डिलीवरी सपोर्ट टीम से जोड़ रहा हूँ। जल्द ही कोई यहाँ जवाब देगा।",
        "ta": "சரி, எங்கள் டெலிவரி உதவிக் குழுவிடம் இணைக்கிறேன். விரைவில் இங்கே பதில் அளிப்பார்கள்.",
    },
    "abuse_close": {
        "en": "I'm sorry for the trouble. I'll close this chat now. If you need help with your delivery, you can reach the Dellivery support desk at {support}. Thank you.",
        "hinglish": "Pareshani ke liye maafi chahte hain. Main yeh chat band kar raha hoon. Delivery mein madad chahiye toh Dellivery support desk se sampark karein: {support}. Dhanyavaad.",
        "hi": "असुविधा के लिए क्षमा करें। मैं यह चैट बंद कर रहा हूँ। डिलीवरी में मदद चाहिए तो Dellivery सपोर्ट डेस्क से संपर्क करें: {support}। धन्यवाद।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். இந்த உரையாடலை இப்போது முடிக்கிறேன். டெலிவரி பற்றி உதவி தேவைப்பட்டால் Dellivery உதவி மையத்தைத் தொடர்பு கொள்ளுங்கள்: {support}. நன்றி.",
    },
    "opt_out_done": {
        "en": "You're unsubscribed. We won't message you again.",
        "hinglish": "Aapko unsubscribe kar diya gaya hai. Hum aapko dobara message nahi karenge.",
        "hi": "आपको अनसब्सक्राइब कर दिया गया है। हम आपको दोबारा संदेश नहीं भेजेंगे।",
        "ta": "நீங்கள் விலகிவிட்டீர்கள். இனி உங்களுக்கு செய்திகள் அனுப்ப மாட்டோம்.",
    },
    "reminder": {
        "en": "Reminder: your {brand} order is waiting to be delivered. ",
        "hinglish": "Reminder: aapka {brand} order delivery ka intezaar kar raha hai. ",
        "hi": "याद दिलाना: आपका {brand} ऑर्डर डिलीवरी का इंतज़ार कर रहा है। ",
        "ta": "நினைவூட்டல்: உங்கள் {brand} ஆர்டர் டெலிவரிக்காக காத்திருக்கிறது. ",
    },
    "write_pending": {
        "en": "Thanks! I've noted it and we're confirming it with the courier system. I'll message you here once it's done.",
        "hinglish": "Shukriya! Maine note kar liya hai, courier system se confirm ho raha hai. Hote hi yahan message karenge.",
        "hi": "धन्यवाद! मैंने नोट कर लिया है, कूरियर सिस्टम से पुष्टि हो रही है। होते ही यहाँ संदेश भेजेंगे।",
        "ta": "நன்றி! குறித்துக் கொண்டோம், கூரியர் அமைப்பில் உறுதிப்படுத்துகிறோம். முடிந்ததும் இங்கே தெரிவிப்போம்.",
    },
    "write_failed": {
        "en": "I couldn't update this automatically. Our delivery team will take care of it and message you here.",
        "hinglish": "Main yeh automatically update nahi kar paaya. Hamari delivery team ise dekhegi aur yahan message karegi.",
        "hi": "मैं इसे अपने-आप अपडेट नहीं कर पाया। हमारी डिलीवरी टीम इसे देखेगी और यहाँ संदेश भेजेगी।",
        "ta": "இதைத் தானாகப் புதுப்பிக்க முடியவில்லை. எங்கள் டெலிவரி குழு இதைக் கவனித்து இங்கே தெரிவிக்கும்.",
    },
    "already_done": {
        "en": "This is already taken care of: {summary}. If you need a change, our delivery team will help.",
        "hinglish": "Yeh pehle hi ho chuka hai: {summary}. Kuch badalna ho toh hamari delivery team madad karegi.",
        "hi": "यह पहले ही हो चुका है: {summary}। कुछ बदलना हो तो हमारी डिलीवरी टीम मदद करेगी।",
        "ta": "இது ஏற்கனவே முடிந்துவிட்டது: {summary}. மாற்றம் தேவைப்பட்டால் எங்கள் டெலிவரி குழு உதவும்.",
    },
    "what_change": {
        "en": "No problem. What would you like to change?",
        "hinglish": "Koi baat nahi. Kya badalna hai?",
        "hi": "कोई बात नहीं। क्या बदलना है?",
        "ta": "பரவாயில்லை. என்ன மாற்ற வேண்டும்?",
    },
    "call_intro": {
        "en": "Hello, this is an automated call from Dellivery about your {brand} order. ",
        "hinglish": "Namaste, yeh Dellivery ki automated call hai, aapke {brand} order ke baare mein. ",
        "hi": "नमस्ते, यह Dellivery की ऑटोमेटेड कॉल है, आपके {brand} ऑर्डर के बारे में। ",
        "ta": "வணக்கம், இது உங்கள் {brand} ஆர்டர் பற்றி Dellivery-இலிருந்து வரும் தானியங்கி அழைப்பு. ",
    },
    "closed_notice": {
        "en": "This chat is closed. If you need help, our delivery team will get in touch.",
        "hinglish": "Yeh chat band ho chuki hai. Madad chahiye toh hamari delivery team aapse sampark karegi.",
        "hi": "यह चैट बंद हो चुकी है। मदद चाहिए तो हमारी डिलीवरी टीम आपसे संपर्क करेगी।",
        "ta": "இந்த உரையாடல் முடிந்துவிட்டது. உதவி தேவைப்பட்டால் எங்கள் டெலிவரி குழு தொடர்பு கொள்ளும்.",
    },
}

SUMMARY = {
    "reattempt": {"en": "delivery on {day}, {slot}", "hinglish": "delivery {day}, {slot}",
                  "hi": "डिलीवरी {day}, {slot}", "ta": "டெலிவரி {day}, {slot}"},
    "address": {"en": "address updated", "hinglish": "address update ho gaya", "hi": "पता अपडेट हो गया",
                "ta": "முகவரி புதுப்பிக்கப்பட்டது"},
    "payment_mode": {"en": "online payment link sent", "hinglish": "online payment link bhej diya",
                     "hi": "ऑनलाइन पेमेंट लिंक भेज दिया", "ta": "ஆன்லைன் பேமெண்ட் லிங்க் அனுப்பப்பட்டது"},
    "rto": {"en": "the order is being returned", "hinglish": "order wapas bheja ja raha hai",
            "hi": "ऑर्डर वापस भेजा जा रहा है", "ta": "ஆர்டர் திருப்பி அனுப்பப்படுகிறது"},
}


def t(key: str, lang: str, **kw) -> str:
    lang = lang if lang in LANGS else "en"
    return T[key][lang].format(**kw)


def fmt_day(d: date, lang: str) -> str:
    lang = lang if lang in LANGS else "en"
    return f"{WEEKDAY[lang][d.weekday()]}, {d.day} {MONTH[lang][d.month - 1]}"


def fmt_slot(slot: str, lang: str) -> str:
    lang = lang if lang in LANGS else "en"
    return SLOT[lang][slot]


def fmt_days(days: list[date], lang: str) -> str:
    sep = {"en": " / ", "hinglish": " / ", "hi": " / ", "ta": " / "}.get(lang, " / ")
    return sep.join(fmt_day(d, lang) for d in days)


def remark(text: str, lang: str) -> str:
    return REMARK.get(text, {}).get(lang, text)
