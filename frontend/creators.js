  (function initCreatorsShowcase() {
    var TOP_CREATORS = [
      { id: 'ashish-vidyarthi', name: 'Ashish Vidyarthi', tag: 'Actor & Storyteller', group: 'Celebrity · Page 7', desc: 'Veteran film actor and culinary travel storyteller bringing warm, high-trust narrative authority to brand campaigns.' },
      { id: 'anup-soni', name: 'Anup Soni', tag: 'Actor & Host', group: 'Celebrity · Page 7', desc: 'Iconic television host and actor with pan-India household recognition across family, fintech, and consumer tech.' },
      { id: 'urja-tanta', name: 'Urja Tanta', tag: 'Lifestyle & Beauty', group: 'Creator · Page 7', desc: 'Gen-Z visual creator known for warm, close-up storytelling across skincare, beauty, and everyday lifestyle.' },
      { id: 'bhavna-monga', name: 'Bhavna Monga', tag: 'Fashion & Festive', group: 'Creator · Page 7', desc: 'Ethnic wear and occasion-styling creator bridging celebratory fashion, jewelry, and aspirational lifestyle.' },
      { id: 'kirti-raheja', name: 'Kirti Raheja', tag: 'Fashion & Curve', group: 'Creator · Page 7', desc: 'Style-forward fashion and eveningwear creator delivering bold, high-confidence brand integrations.' },
      { id: 'sanika-bhoite', name: 'Sanika Bhoite', tag: 'Beauty & Clean Aesthetic', group: 'Creator · Page 7', desc: 'Fresh-faced beauty and skincare creator crafting clean, relatable product reviews and routines.' },
      { id: 'ripu-handa', name: 'Ripu Handa', tag: 'Chef & Culinary', group: 'Talent · Page 7', desc: 'Celebrity chef and food host driving appetizing kitchen integrations for F&B, cookware, and FMCG brands.' },
      { id: 'prabhleen-kaur', name: 'Prabhleen Kaur', tag: 'Fashion & Lifestyle', group: 'Creator · Page 7', desc: 'Vibrant style and lifestyle voice connecting brands with expressive urban audiences.' },
      { id: 'chetan-goel', name: 'Chetan Goel', tag: 'Travel & Menswear', group: 'Creator · Page 7', desc: 'Travel, grooming, and menswear creator producing cinematic destination and lifestyle reels.' },
      { id: 'sanyam-sharma', name: 'Sanyam Sharma', tag: 'Travel & Culture', group: 'Creator · Page 7', desc: 'Conversational storyteller blending travel, youth culture, and authentic brand moments.' },
      { id: 'satish-ray', name: 'Satish Ray', tag: 'Comedy & Commentary', group: 'Talent · Page 7', desc: 'Sharp satirical comedy creator known for character sketches and high-retention narrative brand films.' },
      { id: 'leena-bhushan', name: 'Leena Bhushan', tag: 'Beauty & Editorial', group: 'Creator · Page 7', desc: 'High-glam makeup artist and beauty educator driving authority-led product launches.' }
    ];

    var BOTTOM_CREATORS = [
      { id: 'riyaa-sethi', name: 'Riyaa Sethi', tag: 'Fashion & Eveningwear', group: 'Network · Page 6', desc: 'Editorial fashion creator delivering polished lookbooks and luxury lifestyle integrations.' },
      { id: 'gurmehr-gulati', name: 'Gurmehr Gulati', tag: 'Travel & Resortwear', group: 'Network · Page 6', desc: 'Resort, travel, and contemporary fashion creator crafting sun-soaked destination stories.' },
      { id: 'meghati-awari', name: 'Meghati Awari', tag: 'Ethnic & Beauty', group: 'Network · Page 6', desc: 'Heritage saree, festive styling, and beauty creator resonating with modern Indian shoppers.' },
      { id: 'jasmine-life-escapes-with-j', name: 'Jasmine', tag: 'Life Escapes With J', group: 'Network · Page 6', desc: 'Slow-living travel and aesthetic lifestyle creator with warm, organic visual storytelling.' },
      { id: 'mehreen-rahman', name: 'Mehreen Rahman', tag: 'Culture & Street Style', group: 'Network · Page 6', desc: 'Everyday fashion and lifestyle creator bringing candid, relatable energy to brand briefs.' },
      { id: 'brundha-urs', name: 'Brundha Urs', tag: 'Minimalist Fashion', group: 'Network · Page 6', desc: 'Structured street-style and capsule wardrobe creator with crisp visual direction.' },
      { id: 'disha-negi', name: 'Disha Negi', tag: 'Editorial & Beauty', group: 'Network · Page 6', desc: 'Model and editorial beauty creator ideal for high-contrast skincare and fashion campaigns.' },
      { id: 'alisha-okayalishaaaaa', name: 'Alisha', tag: 'Okayalishaaaaa', group: 'Network · Page 6', desc: 'Youth lifestyle and travel creator blending heritage backdrops with contemporary fashion.' },
      { id: 'anvaya-sharma', name: 'Anvaya Sharma', tag: 'Lifestyle & Cafés', group: 'Network · Page 6', desc: 'Approachable lifestyle and everyday beauty voice suited for consumer D2C storytelling.' },
      { id: 'kajal-nagwani', name: 'Kajal Nagwani', tag: 'Beauty & Luxury', group: 'Network · Page 6', desc: 'Clean beauty and modern glam creator producing studio-grade product spotlights.' },
      { id: 'nishtha-salwan', name: 'Nishtha Salwan', tag: 'Skincare & Lifestyle', group: 'Network · Page 6', desc: 'Warm, camera-natural creator specializing in skincare routines and everyday essentials.' },
      { id: 'muskan-nayyar', name: 'Muskan Nayyar', tag: 'Fashion & Fitness', group: 'Network · Page 6', desc: 'Sleek fashion and wellness creator bringing crisp editorial poise to brand reels.' }
    ];

    var ALL_CREATORS = TOP_CREATORS.concat(BOTTOM_CREATORS);
    var topTrack = document.getElementById('ribbon-top');
    var bottomTrack = document.getElementById('ribbon-bottom');
    var ribbonWraps = Array.prototype.slice.call(document.querySelectorAll('.pc-ribbon-wrap'));

    function buildCard(creator, globalIndex, isDuplicate) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pc-card';
      btn.setAttribute('data-index', String(globalIndex));
      if (isDuplicate) {
        btn.setAttribute('aria-hidden', 'true');
        btn.tabIndex = -1;
      } else {
        btn.setAttribute('aria-label', creator.name + ' — ' + creator.tag);
      }

      var img = document.createElement('img');
      img.className = 'pc-card__img';
      img.src = 'assets/creators/' + creator.id + '.webp';
      img.alt = isDuplicate ? '' : creator.name;
      img.width = 270;
      img.height = 480;
      img.loading = 'eager';
      img.decoding = 'async';

      var scrim = document.createElement('span');
      scrim.className = 'pc-card__scrim';
      scrim.setAttribute('aria-hidden', 'true');

      var meta = document.createElement('span');
      meta.className = 'pc-card__meta';
      meta.setAttribute('aria-hidden', 'true');

      var nameEl = document.createElement('span');
      nameEl.className = 'pc-card__name';
      nameEl.textContent = creator.name;

      var tagEl = document.createElement('span');
      tagEl.className = 'pc-card__tag';
      tagEl.textContent = creator.tag;

      meta.appendChild(nameEl);
      meta.appendChild(tagEl);
      btn.appendChild(img);
      btn.appendChild(scrim);
      btn.appendChild(meta);
      return btn;
    }

    function populateRibbon(trackEl, list, offset) {
      var frag = document.createDocumentFragment();
      for (var pass = 0; pass < 2; pass++) {
        for (var i = 0; i < list.length; i++) {
          frag.appendChild(buildCard(list[i], offset + i, pass === 1));
        }
      }
      trackEl.appendChild(frag);
    }

    populateRibbon(topTrack, TOP_CREATORS, 0);
    populateRibbon(bottomTrack, BOTTOM_CREATORS, TOP_CREATORS.length);

    // Motion toggle
    var isManuallyPaused = false;
    var toggleMotionBtn = document.getElementById('toggle-motion-btn');
    function syncMotionState() {
      var paused = isManuallyPaused || modal.classList.contains('is-open');
      for (var i = 0; i < ribbonWraps.length; i++) {
        ribbonWraps[i].classList.toggle('is-paused', paused);
      }
    }

    if (toggleMotionBtn) {
      toggleMotionBtn.addEventListener('click', function () {
        isManuallyPaused = !isManuallyPaused;
        toggleMotionBtn.setAttribute('aria-pressed', String(isManuallyPaused));
        toggleMotionBtn.textContent = isManuallyPaused ? 'Resume motion' : 'Pause motion';
        syncMotionState();
      });
    }

    // Spotlight Modal
    var modal = document.getElementById('creator-modal');
    var modalImg = document.getElementById('modal-img');
    var modalBadge = document.getElementById('modal-badge');
    var modalName = document.getElementById('modal-name');
    var modalDesc = document.getElementById('modal-desc');
    var modalRequestBtn = document.getElementById('modal-request');
    var modalCloseBtn = document.getElementById('modal-close');
    var modalPrevBtn = document.getElementById('modal-prev');
    var modalNextBtn = document.getElementById('modal-next');
    var activeIndex = 0;
    var lastTriggerEl = null;

    function renderModal(idx) {
      activeIndex = (idx + ALL_CREATORS.length) % ALL_CREATORS.length;
      var c = ALL_CREATORS[activeIndex];
      modalImg.src = 'assets/creators/' + c.id + '.webp';
      modalImg.alt = c.name;
      modalBadge.textContent = c.group + ' · ' + c.tag;
      modalName.textContent = c.name;
      modalDesc.textContent = c.desc;
      modalRequestBtn.textContent = 'Cast in campaign';
      modalRequestBtn.disabled = false;
    }

    function openModal(idx, trigger) {
      lastTriggerEl = trigger || document.activeElement;
      renderModal(idx);
      modal.classList.add('is-open');
      modal.setAttribute('aria-hidden', 'false');
      syncMotionState();
      modalCloseBtn.focus();
    }

    function closeModal() {
      modal.classList.remove('is-open');
      modal.setAttribute('aria-hidden', 'true');
      syncMotionState();
      if (lastTriggerEl && typeof lastTriggerEl.focus === 'function') {
        lastTriggerEl.focus();
      }
    }

    document.getElementById('creators-showcase').addEventListener('click', function (e) {
      var card = e.target.closest('.pc-card');
      if (!card) return;
      openModal(parseInt(card.getAttribute('data-index'), 10) || 0, card);
    });

    document.getElementById('browse-first-btn').addEventListener('click', function () {
      openModal(0, this);
    });
    document.getElementById('open-casting-btn').addEventListener('click', function () {
      openModal(6, this);
    });

    modalCloseBtn.addEventListener('click', closeModal);
    modalPrevBtn.addEventListener('click', function () { renderModal(activeIndex - 1); });
    modalNextBtn.addEventListener('click', function () { renderModal(activeIndex + 1); });
    modalRequestBtn.addEventListener('click', function () {
      modalRequestBtn.textContent = 'Added to shortlist ✓';
      modalRequestBtn.disabled = true;
    });

    modal.addEventListener('click', function (e) {
      if (e.target === modal) closeModal();
    });

    document.addEventListener('keydown', function (e) {
      if (!modal.classList.contains('is-open')) return;
      if (e.key === 'Escape') closeModal();
      else if (e.key === 'ArrowLeft') renderModal(activeIndex - 1);
      else if (e.key === 'ArrowRight') renderModal(activeIndex + 1);
    });
  })();
