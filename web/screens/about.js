// About / Vision screen: the project's definition, principles and limits.
// Content mirrors docs/VISION_AR.md (owner's vision, Arabic) in EN/AR.
(function () {
  "use strict";
  var h = PTOS.h;

  var CONTENT = {
    en: {
      title: "About / Vision",
      definition: "Personal Tools OS is a modular, privacy-first, offline-first personal intelligence and productivity ecosystem designed to integrate document processing, prompt engineering, local and hybrid artificial intelligence, medical education, knowledge management, structured data extraction, learning analytics, and no-code automation into a unified, resource-aware personal workspace.",
      objective: "Its primary objective is to provide a sustainable, user-controlled digital environment that remains functional independently of commercial AI subscriptions while progressively organizing the user's knowledge, learning history, documents, and reusable workflows.",
      notJust: "It is not just a study app, a file converter, or a local AI program. It is one integrated personal workspace where the tools exchange information and work together, instead of dozens of separate programs, sites and subscriptions each solving a small piece.",
      principlesTitle: "The seven principles",
      principles: [
        ["Offline First", "Core functions work without internet; external services are optional."],
        ["Privacy First", "Lectures, documents, chats and personal data stay local; nothing is uploaded automatically."],
        ["Hybrid Intelligence", "Local AI, optional external AI, and plain deterministic processing combined."],
        ["Resource Awareness", "Designed for the computer you have, not an assumed modern GPU machine."],
        ["Integrated Ecosystem", "Each tool can build on the others' output instead of repeating work by hand."],
        ["Human in Control", "AI suggests and generates; sensitive decisions and final approval stay with you."],
        ["Long-Term Independence", "Normal operation never depends on a commercial AI subscription continuing."]
      ],
      ecosystemTitle: "The ecosystem",
      ecosystem: [
        ["Document Ecosystem", "PDF • Word • Excel • PowerPoint"],
        ["AI Ecosystem", "Local AI • Prompts • Hybrid AI"],
        ["Medical Ecosystem", "Lectures • Maps • Exams • Recall"],
        ["Knowledge Ecosystem", "Extraction • Memory • Knowledge"],
        ["Automation & Workflow Engine", "Connecting tools, data and processes"],
        ["Security • Resource Management • Local Storage", "The foundation under everything"]
      ],
      hybridTitle: "Hybrid AI flow",
      hybrid: "Not everything needs the local model. A request can be handled with no AI (deterministic processing), local AI (Qwen on your machine via llama.cpp), or external AI used manually: the app prepares the prompt and context, you use it in ChatGPT, Claude or Muse, then bring the answer back for validation, review and saving. Validation → Review → Save.",
      notTitle: "What it is NOT",
      notList: [
        "Not a replacement for Windows — it is a personal workspace above your OS.",
        "Not a replacement for commercial ChatGPT/Claude models.",
        "Not a certified medical AI for diagnosing patients.",
        "Not an OCR system — scanned image-only files are reported as having no text.",
        "Not a model-training platform — corrections are stored as knowledge, not trained into weights.",
        "Not an advanced semantic-search system for every document.",
        "Not autonomous control of your whole computer."
      ],
      finalTitle: "The final vision: a Personal Intelligence Ecosystem",
      final: "Your Files, Your Knowledge, Your Learning, Your AI, Your Workflows, Your Control. A workspace you own, where your documents, knowledge base, study history, prompts and reusable workflows accumulate — so its value grows over years, without being tied to one company or subscription.",
      fullDoc: "Full vision document (Arabic): docs/VISION_AR.md in the project folder."
    },
    ar: {
      title: "حول المشروع / الرؤية",
      definition: "Personal Tools OS هو مشروع لبناء بيئة عمل شخصية متكاملة، تجمع أدوات الإنتاجية، والذكاء الاصطناعي، والتعليم الطبي، وإدارة المستندات، والمعرفة الشخصية، وتحليل البيانات، والأتمتة، داخل برنامج واحد يعمل محلياً على الكمبيوتر، ويكون تحت السيطرة الكاملة لصاحبه.",
      objective: "الهدف إنه يبقى استثمار طويل الأمد: بيئة رقمية مستدامة تحت سيطرتك، تفضل شغالة من غير اعتماد على اشتراكات الذكاء الاصطناعي التجارية، وتنظم معرفتك وتاريخ مذاكرتك ومستنداتك وعملياتك القابلة لإعادة الاستخدام.",
      notJust: "مش مجرد برنامج للمذاكرة، ولا برنامج لتحويل الملفات، ولا حتى برنامج ذكاء اصطناعي محلي. دي منظومة واحدة، الأدوات اللي جواها تقدر تتبادل المعلومات وتشتغل مع بعضها، بدل عشرات البرامج والمواقع والاشتراكات وكل واحد بيحل جزء صغير.",
      principlesTitle: "المبادئ السبعة",
      principles: [
        ["Offline First", "الوظائف الأساسية تشتغل من غير إنترنت، والخدمات الخارجية اختيارية."],
        ["Privacy First", "المحاضرات والمستندات والمحادثات والبيانات الشخصية محفوظة محلياً، ومفيش رفع تلقائي."],
        ["Hybrid Intelligence", "الجمع بين الذكاء المحلي، والخارجي الاختياري، والعمليات البرمجية اللي مش محتاجة AI."],
        ["Resource Awareness", "تصميم يراعي إمكانيات الكمبيوتر، بدل افتراض جهاز حديث وكارت شاشة قوي."],
        ["Integrated Ecosystem", "كل أداة تستفيد من مخرجات التانية، من غير إعادة نفس الشغل يدوياً."],
        ["Human in Control", "الذكاء يقترح ويولد، والقرارات الحساسة والاعتماد النهائي تحت سيطرتك."],
        ["Long-Term Independence", "التشغيل الطبيعي لا يعتمد على استمرار اشتراك تجاري."]
      ],
      ecosystemTitle: "المنظومة",
      ecosystem: [
        ["Document Ecosystem", "PDF • Word • Excel • PowerPoint"],
        ["AI Ecosystem", "Local AI • Prompts • Hybrid AI"],
        ["Medical Ecosystem", "Lectures • Maps • Exams • Recall"],
        ["Knowledge Ecosystem", "Extraction • Memory • Knowledge"],
        ["Automation & Workflow Engine", "ربط الأدوات والبيانات والعمليات ببعضها"],
        ["Security • Resource Management • Local Storage", "الأساس اللي تحت كل حاجة"]
      ],
      hybridTitle: "مسار الذكاء الهجين",
      hybrid: "مش كل حاجة لازم تتعمل بالموديل المحلي. الطلب ممكن يتنفذ من غير AI (عملية برمجية مباشرة)، أو بذكاء محلي (Qwen على جهازك عبر llama.cpp)، أو بذكاء خارجي يدوي: البرنامج يجهز البرومبت والسياق، تستخدمهم في ChatGPT أو Claude أو Muse، وترجع الإجابة للتحقق والمراجعة والحفظ. Validation → Review → Save.",
      notTitle: "المشروع مش عبارة عن إيه؟",
      notList: [
        "مش بديل كامل لنظام Windows — دي بيئة عمل شخصية فوق نظام التشغيل.",
        "مش بديل لنماذج ChatGPT أو Claude التجارية.",
        "مش نظام ذكاء اصطناعي طبي معتمد لتشخيص المرضى.",
        "مش نظام OCR — الملفات المصورة بدون طبقة نصية بتتبلغ إن مفيهاش نص.",
        "مش منصة لإعادة تدريب الموديلات — التصحيحات معرفة محفوظة، مش تدريب أوزان.",
        "مش نظام بحث دلالي متقدم لكل المستندات.",
        "مش تحكم مستقل في الكمبيوتر بالكامل."
      ],
      finalTitle: "الرؤية النهائية: Personal Intelligence Ecosystem",
      final: "مستنداتك، معرفتك، مذاكرتك، ذكاؤك، عملياتك، وسيطرتك. بيئة شغل شخصية تملكها إنت، تجمع فيها خبرتك وأدواتك ومعرفتك وطريقة مذاكرتك، وتفضل تستفيد منها وتطورها لسنين، من غير ما تبقى مربوط بشركة أو اشتراك معين.",
      fullDoc: "وثيقة الرؤية الكاملة: docs/VISION_AR.md في فولدر المشروع."
    }
  };

  function section(title, body) {
    return h("section", { "class": "card stack" },
      h("h3", { "class": "section-title" }, title), body);
  }
  function pairCards(pairs) {
    return h("div", { "class": "card-grid" }, pairs.map(function (pair) {
      return h("div", { "class": "card stack" },
        h("strong", null, pair[0]),
        h("p", { "class": "muted" }, pair[1]));
    }));
  }

  PTOS.registerScreen({
    id: "about",
    title: "About / Vision",
    titleAr: "حول المشروع / الرؤية",
    group: "system",
    render: function (el, api) {
      var c = CONTENT[api.lang() === "ar" ? "ar" : "en"];
      el.textContent = "";
      el.appendChild(h("div", { "class": "stack" },
        h("div", { "class": "page-head" },
          h("h2", { "class": "page-title" }, c.title),
          h("p", { "class": "page-sub" }, c.notJust)),
        section(c.title, h("div", { "class": "stack" },
          h("p", null, h("strong", null, c.definition)),
          h("p", null, c.objective))),
        section(c.principlesTitle, pairCards(c.principles)),
        section(c.ecosystemTitle, pairCards(c.ecosystem)),
        section(c.hybridTitle, h("p", null, c.hybrid)),
        section(c.notTitle, h("ul", { "class": "stack" },
          c.notList.map(function (item) { return h("li", null, item); }))),
        section(c.finalTitle, h("div", { "class": "stack" },
          h("p", null, c.final),
          h("p", { "class": "muted small" }, c.fullDoc)))
      ));
    }
  });
})();
