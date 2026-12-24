# Prețuri la alimente

Prețurile de referință ale unor alimente de bază în șapte lanțuri de magazine din România, luate o dată pe zi din
[Monitorul Prețurilor](https://monitorulpreturilor.info) (Consiliul Concurenței, date deschise, Legea 179/2022).

- `preturi.json`: rezultatul de azi. Pentru fiecare ingredient și lanț, cele mai ieftine ambalaje potrivite, cu prețul pe kilogram (`pk`).
- `fetch.py`: ia sortimentul câte unui magazin de referință din fiecare lanț, o cerere pe rând, cu pauză.
- `match.py`: potrivește produsele cu ingredientele din `ingrediente.json` și oprește publicarea dacă datele de azi arată prost.
- Rulează zilnic prin GitHub Actions (`.github/workflows/preturi.yml`).

Prețurile sunt orientative și pot varia între magazine. Proiect independent, fără legătură cu Consiliul Concurenței sau cu magazinele.
