# Final visual identity

The [narrated V3.2 film](../assets/transfusion-intro-v3.2.mp4) is the visual
reference. The [identity review board](review/final-identity-review.png)
compares film frames with the wordmark, hero, social artwork and technical
graphics. The [final film review](review/transfusion-final-film-polish.md)
records the finishing decision.

## Colour and light

| Use | Colour |
| --- | --- |
| Film field | #10090c |
| Shadow edge | #090608 |
| Atmospheric light | #371219 |
| Illuminated scarlet | #ff514b |
| Pale type | #ffe4d9 |
| Secondary type | #d19a91 |
| Rules | #713039 |
| Light-surface wordmark | #b82e35 |
| Monochrome ink | #161114 |

Use a restrained radial light on dark artwork. Social lettering uses a soft
red halo beneath a sharp outline. Film frames retain their original bloom,
grain and reflected title treatment. Keep technical labels and code sharp.

## Typography and marks

The custom Roman-capital wordmark uses the approved outlines in
[brand_lettering.py](../../scripts/brand_lettering.py). The
[primary](../assets/logo.svg), [light](../assets/logo-light.svg),
[dark](../assets/logo-dark.svg) and [monochrome](../assets/logo-mono.svg)
variants preserve the same geometry. Use the [favicon](../assets/favicon.svg)
or [avatar](../assets/avatar.svg) at small square sizes. Keep clear space
of at least one quarter of the cap height around the wordmark.

Film display type uses Georgia or a system serif. Technical labels and code
use Consolas or a system monospace. Documentation headings use system sans
type. No font files are distributed.

## Composition and exports

The [desktop hero](../assets/hero.svg) is 1120 × 300 and the
[mobile hero](../assets/hero-mobile.svg) is 480 × 300. Both use captured
source and generated Blood code. The [social artwork](../assets/social.svg)
and [PNG](../assets/social.png) are 1200 × 630, with the wordmark and taglines
inside a 70 px horizontal margin. The film is 1920 × 1080. Supporting
[film stills](../assets/film-stills/opening.jpg) are 960 × 540.

Use the wordmark above the README tagline and the clickable film poster
near the top. The poster opens the MP4 with narration. The animated WebP is
available as a separate silent preview. Keep the official
Blood film remotely embedded in its attributed section.

Technical graphics use pale labels, fine red rules and dark fields. Preserve
the data, legends and distinctions in charts. Regenerate the graphics with
`python scripts/brand_final.py` and the social PNG with
`node scripts/render_brand_final.mjs`. The latter requires Edge or Chromium
via TRANSFUSION_BROWSER and the film stills.
