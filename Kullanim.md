# Oyun Merkezi

Windows 10 ve 11 için tam ekran Python oyun kütüphanesi. Python 3.10 veya üzeri, Tkinter ve Pillow gerekir. Bu bilgisayardaki Python 3.15 x64 için Pillow proje klasöründe hazır. Başka bir Python sürümüyle çalıştırmak için `py -3 -m pip install -r requirements.txt` komutunu kullan.

**Baslat.bat** dosyasını aç. Uygulama yerel oyunları otomatik tarar. Pencere modunda başlatmak için terminalde `py -3 oyun_merkezi.py --pencere` çalıştır.

| Platform | Otomatik algılama | Yüklü olmayan oyunlar |
| --- | --- | --- |
| Steam | Steam ve ek disklerdeki Steam kütüphaneleri | Ayarlar'da SteamID64 ve Web API anahtarını gir veya AppID ile elle ekle. **Kur** Steam'in kurulum penceresini açar. |
| Epic Games | Epic Games Launcher ve Legendary kurulum kayıtları | Legendary ile Epic hesabını bağla. **Kur** seçili oyunun Legendary kurulumunu başlatır. Epic Launcher'da yarım kalan kurulumlar kendi istemcisine yönlendirilir. |
| Xbox / Microsoft Store | GDK ve Xbox uzantısı bulunan kayıtlı oyunlar, varsayılan disklerdeki `XboxGames` ve Ayarlar'daki özel klasör | Mağaza bağlantısı veya 12 karakterli ürün kimliğiyle elle ekle. **Kur** Microsoft Store ürün sayfasını açar. Xbox hesabı ve Game Pass kataloğuna Xbox uygulamasından erişilir. |
| GOG | Windows kurulum kayıtları | GOG oyunları kurulduktan sonra algılanır. |
| Ubisoft Connect | Windows kurulum kayıtları | Ubisoft Connect oyunları kurulduktan sonra algılanır. |
| Diğer platformlar | **Oyun ekle** ile `.exe`, `.lnk` veya `.url` seç | Battle.net, EA app ve benzeri istemcilerin oyun kısayollarını ekleyebilirsin. |

SteamID64 için **Ayarlar → SteamID64’ümü bul** düğmesine bas. Steam oturumunu açıp hesap ayrıntılarındaki 17 haneli **Steam ID**'yi kopyala. [Steam hesap ayrıntıları](https://store.steampowered.com/account/) · [SteamID yardım sayfası](https://help.steampowered.com/tr/faqs/view/2816-BE67-5B69-0FEC)

Steam hesap kütüphanesini görmek için Steam profilindeki **Oyun ayrıntıları** görünürlüğünü kontrol et. API anahtarı yerel ayar dosyasında saklanır ve istek Steam Web API'ye gönderilir. [Steam Web API](https://partner.steamgames.com/doc/webapi/iplayerservice) · [Steam anahtar sayfası](https://steamcommunity.com/dev/apikey)

Epic kitaplığını bağlamak için [Legendary'nin Windows sürümünü](https://github.com/legendary-gl/legendary/releases) indir. **Ayarlar** bölümünden `legendary.exe` dosyasını seç, **Epic oturumu aç** düğmesini kullan ve oturum açma işlemini tamamla. Ardından **Epic hesap kütüphanesini getir** seçeneğini açıp **Kaydet ve tara** düğmesine bas. Kurulum onayı Legendary penceresinde alınır.

- **Fare** · Oyun kapağına tek tıkla oyunu aç veya kurulumunu başlat.
- **Klavye** · Oklar seçim, Enter oyna veya kur, Page Up/Page Down grup değiştirir, F2 ayrıntılar, F5 tara, F10 menü, F11 ekran modu, Ctrl+F ara. Delete, elle eklenmiş oyunun kaydını kaldırır.
- **XInput kumanda** · Oyunlarda yukarı/aşağı satır, sol/sağ sütun değiştirir. İlk sütundan sola basarak platform listesine geçebilirsin. Listede yukarı/aşağı ilerle, A ile platformu seç ve sağa basarak oyunlara dön. LT/RT de doğrudan platform değiştirir. A oyunu açar, Y ayrıntıları açar, X favoriyi değiştirir, LB/RB sekme değiştirir. Görünüm tuşu filtreleri açar, B geri döner. Ayrıntılarda sol ve sağ ile ekran görüntülerini değiştir. İlk oyun satırından yukarı çıkarak **Kapat**'a ulaşabilirsin.
- **Ana ekran**, son açtığın oyunları ve favorileri öne çıkarır. **Kütüphaneye git** ile bütün yüklü oyunlara ulaşabilirsin. **Kurulabilir**, bağladığın hesaplardan veya elle eklediğin kayıtlardan henüz kurulmamış oyunları gösterir. **Mağaza**, Türkiye bölgesindeki ücretsiz Steam oyunlarını ve aktif Epic fırsatlarını gösterir. Steam'de **Kur** istemcide kurulumu açar. Epic'te **Epic’te al** teklif sayfasını açar. Game Pass için Mağaza sekmesinde Xbox filtresini seçip Xbox uygulamasını aç.
- Platform adları solda sabit durur. Bir platform seçtiğinde sağdaki dikey kaydırılabilir oyun ızgarası güncellenir. Fare tekerleği ile satırları kaydırabilirsin. Izgara başlığından tür gruplarını açabilirsin. Sağ üstteki **Menü** simgesi veya kumandadaki **Menü** tuşu **Kontrol merkezi**'ni açar. Gruplama biçimi ve platform filtresi **Filtreler ve gruplama** bölümündedir. Ekran modu, küçültme, kapatma ve Xbox/PlayStation tuş simgeleri de Kontrol merkezi'nden değiştirilebilir.
- **Platforma göre** görünümde Steam, Epic ve diğer platformların ayrı grupları vardır. **Türe göre** görünüm mağaza türlerini kullanır. Birden fazla türü olan oyun ilgili gruplarda görünür. Tür bilgisi bulunamayan oyunlar **Tür bilgisi yok** grubunda kalır.
- Favoriler, bağlantı ayarları ve eklenen oyunlar `%LOCALAPPDATA%\OyunMerkezi\ayarlar.json` dosyasına kaydedilir. Kurulum durumunu hemen güncellemek için F5 kullanabilirsin.
- Seçili oyunun özeti ana ekranda görünür. **Ayrıntılar** bölümü açıklamayı, geliştiriciyi, yayıncıyı, tarihi ve diğer mağaza bilgilerini mevcut olduklarında gösterir. Bilgiler Steam, Epic Games Store, Microsoft Store veya GOG kaydından alınır. Platform kaydı bulunamazsa Steam'de eşleşen oyun kullanılabilir. Ayrıntılarda kaynak ve mağaza bağlantısı gösterilir.
- Oyun görselleri mağaza kataloglarından alınır, ilk yüklemeden sonra `%LOCALAPPDATA%\OyunMerkezi\gorseller` klasöründe saklanır.

## Varsayılan arka plan

`assets/gece.png` yerleşik ImageGen aracıyla üretildi. Üretim istemi aşağıdadır.

> Create an original cinematic background still for a 16:9 full-screen PC game launcher. A photoreal midnight alpine landscape under an electric-blue aurora, with a low silhouette of sharp mountain ridges, light atmospheric mist and a dark still lake. The saturated indigo-to-cyan aurora and distinct layered summit silhouette occupy the upper right. Keep the left third very dark midnight navy, low contrast, and quiet for white interface text. The bottom third falls gently into near-black blue for overlapping game covers. Restrained high-end cinematic color grading, subtle grain. Only landscape artwork; no text, logos, shapes from any console, watermarks, interface elements, or subjects in foreground.
