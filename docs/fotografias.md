# Imagens da página pública

As imagens de serviços são referências de catálogo do [Pexels](https://www.pexels.com/license/). Não representam trabalhos realizados pela BlackBarber. O cadastro de cada estabelecimento pode substituir as fotos padrão por imagens próprias.

| Arquivo em app/static/assets | Uso | Origem |
| --- | --- | --- |
| service-combo.webp | Corte e barba | [Pexels 7518733](https://www.pexels.com/photo/close-up-shot-of-a-bearded-man-getting-a-haircut-7518733/) |
| service-degrade.webp | Degradê | [Pexels 7460149](https://www.pexels.com/photo/photo-of-man-with-facial-hair-and-trendy-hairstyle-7460149/) |
| service-social.webp | Corte social | [Pexels 4351729](https://www.pexels.com/photo/man-having-a-haircut-4351729/) |
| service-sobrancelha.webp | Sobrancelha | [Pexels 1319428](https://www.pexels.com/photo/close-up-photography-of-man-s-right-eye-1319428/) |
| barber-hero.webp | Imagem padrão de barbearia | [Pexels 1813272](https://www.pexels.com/photo/men-cutting-hair-1813272/) |

A máquina de corte da abertura foi modelada para o CortaFlow. O arquivo scripts/render_clipper.py gera o WebP transparente no Blender 5.2. A página usa apenas o resultado renderizado, com movimento em CSS e respeito à preferência de redução de movimento. A fonte Anton vem com a licença em app/static/assets/anton-OFL.txt.
