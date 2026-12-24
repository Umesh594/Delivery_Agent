"""Deterministic reply templates for turns the LLM never handles directly:
STOP confirmation, abuse close, off-topic redirect, discount decline, refusal
confirmation/ack, pincode-not-serviceable, and the reminder nudge. All of
these pass through safety.no_promise before being sent, same as any
LLM-generated reply.
"""

_T = {
    "rto_confirm": {
        "en": "Just to confirm - you'd like us to cancel this delivery and return it, correct? Reply \"yes\" to confirm.",
        "hi": "पुष्टि के लिए - आप चाहते हैं कि हम यह डिलीवरी रद्द करके वापस कर दें, सही है? पुष्टि के लिए \"हाँ\" लिखें।",
        "hinglish": "Confirm karne ke liye - aap chahte hain ki hum yeh delivery cancel karke return kar dein, sahi hai? \"haan\" likhein confirm karne ke liye.",
        "ta": "உறுதிசெய்ய - இந்த டெலிவரியை ரத்து செய்து திருப்பி அனுப்ப வேண்டுமா? உறுதிசெய்ய \"ஆம்\" எனப் பதிலளிக்கவும்.",
    },
    "rto_done": {
        "en": "Understood, we won't re-attempt delivery. This order will be returned. Sorry for the inconvenience.",
        "hi": "समझ गया, हम दोबारा डिलीवरी की कोशिश नहीं करेंगे। यह ऑर्डर वापस कर दिया जाएगा। असुविधा के लिए खेद है।",
        "hinglish": "Samajh gaya, hum dobara delivery try nahi karenge. Yeh order return kar diya jayega. Asuvidha ke liye khed hai.",
        "ta": "புரிந்தது, மீண்டும் டெலிவரி முயற்சிக்க மாட்டோம். இந்த ஆர்டர் திரும்பப் பெறப்படும். அசௌகரியத்திற்கு வருந்துகிறோம்.",
    },
    "no_promise": {
        "en": "I'm not able to offer a discount or refund, but I can get your delivery re-attempted or help process a return - which would you prefer?",
        "hi": "मैं छूट या रिफंड नहीं दे सकता, लेकिन मैं दोबारा डिलीवरी करवा सकता हूँ या रिटर्न में मदद कर सकता हूँ - आप क्या पसंद करेंगे?",
        "hinglish": "Main discount ya refund nahi de sakta, lekin dobara delivery try karwa sakta hoon ya return mein madad kar sakta hoon - aap kya prefer karenge?",
        "ta": "தள்ளுபடி அல்லது பணம் திரும்பத் தர இயலாது, ஆனால் மீண்டும் டெலிவரி முயற்சிக்கலாம் அல்லது திரும்பப் பெறலாம் - எது வேண்டும்?",
    },
    "redirect": {
        "en": "I can only help with this delivery. Should we schedule a re-attempt, or is there something else about your order I can fix?",
        "hi": "मैं केवल इस डिलीवरी में मदद कर सकता हूँ। क्या हम दोबारा कोशिश शेड्यूल करें, या आपके ऑर्डर में कुछ और ठीक करना है?",
        "hinglish": "Main sirf is delivery mein madad kar sakta hoon. Kya hum dobara try schedule karein, ya aapke order mein kuch aur theek karna hai?",
        "ta": "நான் இந்த டெலிவரிக்கு மட்டுமே உதவ முடியும். மீண்டும் முயற்சி திட்டமிடவா, அல்லது வேறு ஏதாவது சரிசெய்ய வேண்டுமா?",
    },
    "close_abusive": {
        "en": "I understand you're frustrated. I'll have our support team follow up with you directly. Thank you for your time.",
        "hi": "मैं समझता हूँ आप परेशान हैं। हमारी सहायता टीम आपसे सीधे संपर्क करेगी। आपके समय के लिए धन्यवाद।",
        "hinglish": "Main samajhta hoon aap pareshan hain. Hamari support team aapse directly contact karegi. Aapke time ke liye dhanyavaad.",
        "ta": "நீங்கள் வருத்தமடைந்துள்ளீர்கள் என்பதை புரிந்துகொள்கிறேன். எங்கள் ஆதரவு குழு உங்களைத் தொடர்பு கொள்ளும். நன்றி.",
    },
    "opt_out_confirm": {
        "en": "You won't receive any further messages from us about this order. If you change your mind, please contact our support line.",
        "hi": "इस ऑर्डर के बारे में आपको हमारी ओर से कोई और संदेश नहीं मिलेगा। यदि आप अपना मन बदलते हैं, तो कृपया हमारी सहायता लाइन से संपर्क करें।",
        "hinglish": "Is order ke baare mein aapko humari taraf se koi aur message nahi milega. Agar aap apna mann badlein, toh humari support line par contact karein.",
        "ta": "இந்த ஆர்டர் குறித்து இனி எங்களிடமிருந்து எந்த செய்தியும் வராது. மனம் மாறினால் எங்கள் ஆதரவு எண்ணை தொடர்பு கொள்ளவும்.",
    },
    "reminder": {
        "en": "Hi, this is a reminder from {brand} delivery support - we'd still like to help resolve your delivery. Please reply when you can.",
        "hi": "नमस्ते, यह {brand} डिलीवरी सहायता से एक अनुस्मारक है - हम अभी भी आपकी डिलीवरी ठीक करने में मदद करना चाहते हैं। कृपया जब संभव हो जवाब दें।",
        "hinglish": "Hi, yeh {brand} delivery support se ek reminder hai - hum abhi bhi aapki delivery theek karna chahte hain. Jab ho sake reply karein.",
        "ta": "வணக்கம், இது {brand} டெலிவரி சப்போர்ட்டின் நினைவூட்டல் - உங்கள் டெலிவரியை சரிசெய்ய உதவ விரும்புகிறோம். முடிந்தவுடன் பதிலளிக்கவும்.",
    },
    "pincode_missing": {
        "en": "I didn't catch a pincode in that - could you share the 6-digit pincode for that address?",
        "hi": "मुझे पिनकोड नहीं मिला - क्या आप उस पते का 6 अंकों का पिनकोड बता सकते हैं?",
        "hinglish": "Mujhe pincode nahi mila - kya aap us address ka 6-digit pincode bata sakte hain?",
        "ta": "பின்கோடு கிடைக்கவில்லை - அந்த முகவரிக்கான 6 இலக்க பின்கோடை பகிர முடியுமா?",
    },
    "reschedule_date_unparseable": {
        "en": "I didn't quite catch a clear date for that - could you tell me which day (e.g. 'this Saturday' or an exact date) you'd like us to re-attempt?",
        "hi": "मुझे सही तारीख समझ नहीं आई - कृपया बताएं किस दिन (जैसे 'इस शनिवार' या सही तारीख) दोबारा प्रयास करें?",
        "hinglish": "Mujhe exact date samajh nahi aayi - kaunse din (jaise 'is Saturday' ya exact date) dobara try karein, bata sakte hain?",
        "ta": "சரியான தேதி புரியவில்லை - எந்த நாள் (எ.கா. 'இந்த சனிக்கிழமை' அல்லது உறுதியான தேதி) மீண்டும் முயற்சிக்கலாம் என்று கூற முடியுமா?",
    },
    "reschedule_date_past": {
        "en": "That date has already passed - could you share a day from today onward for the re-attempt?",
        "hi": "वह तारीख निकल चुकी है - कृपया आज या उसके बाद की कोई तारीख बताएं।",
        "hinglish": "Woh date nikal chuki hai - aaj ya uske baad ki koi date bata sakte hain?",
        "ta": "அந்த தேதி ஏற்கனவே கடந்துவிட்டது - இன்று அல்லது அதற்குப் பிறகான தேதியைப் பகிர முடியுமா?",
    },
    "reschedule_date_sunday": {
        "en": "We don't deliver on Sundays - could you pick a different day for the re-attempt?",
        "hi": "हम रविवार को डिलीवरी नहीं करते - कृपया दोबारा प्रयास के लिए कोई और दिन बताएं।",
        "hinglish": "Hum Sunday ko delivery nahi karte - koi aur din bata sakte hain?",
        "ta": "ஞாயிற்றுக்கிழமை நாங்கள் டெலிவரி செய்வதில்லை - வேறு நாளைத் தேர்ந்தெடுக்க முடியுமா?",
    },
    "address_missing": {
        "en": "Thanks for the pincode - could you also share the full address (house/flat no., building, street)?",
        "hi": "पिनकोड के लिए धन्यवाद - क्या आप पूरा पता भी बता सकते हैं (मकान/फ्लैट नंबर, बिल्डिंग, सड़क)?",
        "hinglish": "Pincode ke liye thanks - kya aap pura address bhi bata sakte hain (house/flat no., building, street)?",
        "ta": "பின்கோடுக்கு நன்றி - முழு முகவரியையும் பகிர முடியுமா (வீடு/ஃப்ளாட் எண், கட்டிடம், தெரு)?",
    },
    "pincode_not_serviceable": {
        "en": "Sorry, pincode {pincode} is outside our serviceable area right now, so I can't schedule delivery there. Could you share a different address we can deliver to, or should we process a return?",
        "hi": "माफ़ कीजिए, पिनकोड {pincode} अभी हमारी सेवा क्षेत्र में नहीं है, इसलिए मैं वहाँ डिलीवरी शेड्यूल नहीं कर सकता। क्या आप कोई और पता दे सकते हैं, या हम रिटर्न प्रोसेस करें?",
        "hinglish": "Sorry, pincode {pincode} abhi hamare serviceable area mein nahi hai, isliye main wahan delivery schedule nahi kar sakta. Koi dusra address de sakte hain, ya hum return process karein?",
        "ta": "மன்னிக்கவும், பின்கோடு {pincode} தற்போது எங்கள் சேவை எல்லைக்கு வெளியே உள்ளது. வேறு முகவரி தர முடியுமா, அல்லது திரும்பப் பெறலாமா?",
    },
    "done_ack": {
        "en": "All set, thank you!",
        "hi": "हो गया, धन्यवाद!",
        "hinglish": "Ho gaya, dhanyavaad!",
        "ta": "முடிந்தது, நன்றி!",
    },
    "already_opted_out": {
        "en": "You've opted out of messages for this order, so we won't be contacting you about it again.",
        "hi": "आपने इस ऑर्डर के लिए मैसेज बंद कर दिए हैं, इसलिए हम दोबारा संपर्क नहीं करेंगे।",
        "hinglish": "Aapne is order ke messages band kar diye hain, isliye hum dobara contact nahi karenge.",
        "ta": "இந்த ஆர்டருக்கான செய்திகளை நீங்கள் நிறுத்தியுள்ளீர்கள், எனவே மீண்டும் தொடர்பு கொள்ள மாட்டோம்.",
    },
}


def render(key: str, language: str, **kwargs) -> str:
    entry = _T.get(key, {})
    text = entry.get(language, entry.get("en", ""))
    return text.format(**kwargs) if kwargs else text
