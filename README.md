# Oyun Merkezi

Windows için kumandayla kullanılabilen tam ekran Python oyun başlatıcısı. Yüklü oyunları tek kütüphanede toplar, oyun kapaklarını ve ayrıntılarını gösterir, desteklenen platformlarda kurulum akışını açar.

## Kurulum

Windows 10 veya 11 ve Tkinter içeren Python 3.10 veya üzeri gerekir. Proje klasöründe Pillow'u kur:

```powershell
py -3 -m pip install -r requirements.txt
```

**Baslat.bat** dosyasını aç veya terminalde `py -3 oyun_merkezi.py` komutunu çalıştır. Pencere modunda başlatmak için komuta `--pencere` ekle.

## Kullanım

- **Ana ekran** son açtığın ve favori oyunlarına hızlı erişim sağlar. Seçili oyunun görseli, özeti ve **Oyna** düğmesi burada yer alır.
- **Kütüphane** yüklü oyunları gösterir. Steam, Epic, Xbox, GOG ve Ubisoft Connect kurulumlarını tarar.
- **Kurulabilir** bağlı Steam ve Epic hesaplarında veya elle eklenen kayıtlarda bulunan yüklü olmayan oyunları gösterir.
- **Mağaza** Türkiye bölgesindeki ücretsiz Steam oyunlarını ve aktif Epic tekliflerini gösterir.
- **Gruplama** ile oyunları platformlara veya mağaza türlerine göre ayrı gruplarda gezebilirsin.
- **Platform listesi** solda kalır. Oyunlar sağdaki dikey kaydırılabilir ızgarada yer alır.
- **Oyun bilgileri** mağaza kaynaklarından alınır. Seçili oyunun özeti ana ekranda, açıklaması ve kaynak bağlantısı ayrıntılarda gösterilir.
- **Kumanda** ile A seçer veya başlatır, Y ayrıntıları açar, LB/RB sekme ve LT/RT platform değiştirir.

Hesap bağlantıları, platforma göre kurulum ve diğer kontroller için [Türkçe kullanım kılavuzuna](Kullanim.md) bak.
