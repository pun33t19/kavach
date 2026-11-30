// Customer-facing safety copy per customer language. Native speakers must review before the demo.
export const PAUSE_COPY = {
  hinglish: {
    question: "Kya koi khud ko police ya CBI bata kar aapko paise bhejne ko keh raha hai?",
    yes: "Haan", no: "Nahi",
    officers: "Asli officer kabhi paise nahi maangte.",
  },
  hi: {
    question: "क्या कोई खुद को पुलिस या सीबीआई बताकर आपसे पैसे भेजने को कह रहा है?",
    yes: "हाँ", no: "नहीं",
    officers: "असली अधिकारी कभी पैसे नहीं माँगते।",
  },
  ta: {
    question: "காவல்துறை அல்லது சிபிஐ அதிகாரி என்று சொல்லி யாராவது உங்களை பணம் அனுப்பச் சொல்கிறார்களா?",
    yes: "ஆம்", no: "இல்லை",
    officers: "உண்மையான அதிகாரிகள் ஒருபோதும் பணம் கேட்பதில்லை.",
  },
  te: {
    question: "పోలీసు లేదా సీబీఐ అధికారి అని చెప్పుకుంటూ ఎవరైనా మిమ్మల్ని డబ్బు పంపమని అడుగుతున్నారా?",
    yes: "అవును", no: "కాదు",
    officers: "నిజమైన అధికారులు ఎప్పుడూ డబ్బు అడగరు.",
  },
  mr: {
    question: "पोलीस किंवा सीबीआय अधिकारी असल्याचे सांगून कोणी तुम्हाला पैसे पाठवायला सांगत आहे का?",
    yes: "हो", no: "नाही",
    officers: "खरे अधिकारी कधीही पैसे मागत नाहीत.",
  },
};

export const rupees = (n) => "₹" + Number(n).toLocaleString("en-IN");
