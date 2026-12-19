# Codex görev kuyruğu

Ev laptopunda tek bir Git projesi için çalışır. Gerekenler Node.js, oturum açılmış Codex CLI ve bir yerel kuyruk klasörüdür.

## Çalıştırma

```powershell
node src/worker.mjs C:\projeler\uygulamam .\kuyruk --watch
```

Kuyrukta `inbox` yeni görevleri alır ve `processing` alınan görevlerin kaydını tutar. Yeni sonuçlar proje klasöründeki `products/queue/<kuyruk-kimliği>/` dizinine yazılır. `--watch` üç saniyede bir yeni görev arar. Bu seçenek olmadan mevcut görevleri bir kez işler.

Kuyruğa görev eklemek için önce geçici dosyaya yaz, sonra görev adını ver. Her görev için yeni bir dosya adı kullan.

```powershell
@{ prompt = 'Ana sayfayı incele ve mobil görünümün ekran görüntüsünü al.'; screenshot = $true } |
  ConvertTo-Json | Set-Content -Encoding utf8 .\kuyruk\inbox\mobil.tmp
Rename-Item .\kuyruk\inbox\mobil.tmp mobil.json
```

Sonuç `products\queue\<kuyruk-kimliği>\mobil\response.txt` dosyasına yazılır. Codex ekran görüntüsünü alabilirse aynı klasörde `screenshot.png` oluşur. `status.json` görevin bittiğini, varsa hatayı ve PNG durumunu gösterir. Ekran görüntüsü için Codex'in hedef uygulamayı çalıştırabilmesi veya tarayıcıda açabilmesi gerekir.

Görevleri güvenilir, yetkili bir kaynaktan kuyruğa koy. Codex görev sırasında proje dosyalarını düzenleyebilir. İşçi kapanırsa `status.json` oluşmamış görevleri projeyi kontrol ettikten sonra yeni bir adla kuyruğa al. Aynı proje için tek işçi çalıştır.

## Gmail bağlantısı

Gmail işçisini ev laptopunda çalıştır. Kod, `barankirdar99@gmail.com` veya `baratonremoteis@gmail.com` adresinden `baratonremoteev@gmail.com` gelen kutusuna ulaşan kimliği doğrulanmış düz metin mesajları işler. Konu serbesttir. Yanıtı aynı konuşmada yalnızca görevi gönderen adrese gönderir.

1. Google Cloud Console'da Gmail API'yi etkinleştir ve masaüstü OAuth istemcisi oluştur. OAuth uygulaması test modundaysa ev hesabını test kullanıcısı olarak ekle.
2. İstemci dosyasını proje klasörünün dışındaki özel bir klasöre `credentials.json` adıyla kaydet. İlk çalıştırmada aynı klasöre `token.json` yazılır. Bu dosyaları paylaşma.
3. Ev laptopunda Python ve Node.js kurulu, Codex CLI oturumu açık olmalı. Terminalde şu komutları çalıştır ve tarayıcıdaki ilk girişte ev hesabını seç.

```powershell
.\Start-Remoter.ps1 -Project C:\projeler\uygulamam -Config C:\remoter-ozel
```

İlk deneme için `barankirdar99@gmail.com` adresinden ev hesabına yeni bir e-posta gönder. Konu örneği `Codex: Mobil menüyü düzelt`. PNG istersen gövdenin ilk satırına `Ekran görüntüsü: evet` yaz ve promptu altına ekle. İlk denemede küçük bir kişisel proje görevi kullan. Yeni bir görev için yeni bir e-posta oluştur.

Evdeki işçi boşta Gmail'i varsayılan olarak 5 saniyede bir kontrol eder. Görevler sırayla çalışır ve devam eden bir görev tamamlanınca kontroller sürer. Gmail bağlantısı kendi yerel kuyruğunu kullanır. Aynı kuyrukta ikinci bir işçi başlatma.


Güncel Windows arayüzü için eski Remoter penceresini kapat, aynı klasördeki `remoterv1_1.exe` dosyasına çift tıkla ve **Başlat**'a bas. Yalnızca pencere açıldıktan sonra Gmail'e ulaşan e-postalar işlenir. **Aralığı güncelle** düğmesi kontrol süresini yeniden başlatmadan değiştirir. Pencere son başarılı Gmail kontrolünün tarih ve saatini gösterir. **Durdur** varsa bekleyen onayı reddeder ve mevcut iş bittikten sonra izlemeyi kapatır.

Yerel web uygulamasının ekran görüntüsünü Edge ile almak için mesajın ilk satırına `Önizleme adresi: http://localhost:5173` yaz ve altına promptu ekle. Adresi projenin ev laptopunda çalışan önizleme adresiyle değiştir. Worker görev bitince PNG alır. Sunucu çalışmıyorsa veya sayfa açılamıyorsa sebebi metin yanıtında görünür. Yalnızca `Ekran görüntüsü: evet` yazarsan ekran görüntüsünü Codex'in almasını ister.

Proje klasörünün Dosya Gezgini görüntüsü için e-postanın ilk satırına `Ekran görüntüsü: gezgin` yaz. Bu satır tek başına yeterli. Altına bir Codex görevi eklersen Gezgin görüntüsü görevden sonra alınır. Windows oturumu kilitsiz olmalı ve worker bu EXE üzerinden başlatılmalı.

[Google Gmail API masaüstü kurulumu](https://developers.google.com/workspace/gmail/api/quickstart/python)

### Dosya ekleri

Her dosya için e-postanın başına bir `Attach:` satırı yaz. Projeye göre bağıl yol kullan. `output/` öneki yalnızca o görevin çıktı klasörünü seçer. Birden fazla dosyayı paketlemek için `ZIP: yes` ekle.

```text
Attach: README.md
Attach: output/build-report.txt
ZIP: yes

Build durumunu özetle ve build-report.txt dosyasını görev çıktı klasörüne yaz.
```

Yalnızca var olan bir dosyayı istemek için `Attach: README.md` tek başına yeterli. Dosya ve ZIP sınırı 1.000.000 bayttır. ZIP sınırı aşarsa uygun dosyalar ayrı ayrı eklenir. Bulunamayan, özel veya sınırı aşan dosyalar yanıt gövdesinde listelenir. Gezgin ve web önizlemesi komutları bu satırlarla birlikte kullanılabilir.

### E-posta onayları

Codex App Server tek bir komut veya dosya değişikliği için onay isterse Remoter eylemi ve sebebini e-postayla gönderir. Görevi başlatan Gmail hesabından bu onay e-postasının **Yanıtla** düğmesine bas. Onaylamak için ilk satıra şunu yaz.

```text
Approve
```

Reddetmek için `Deny` yaz. Her onay e-postası bir karar alır ve 10 dakika sonra süresi dolar. Sonuç Remoter penceresine ve yapılandırma klasöründeki `approvals.jsonl` dosyasına yazılır. Daha geniş ağ veya klasör yetkisi gibi tek eyleme indirgenemeyen istekler için Remoter e-postayla yerel Codex uygulamasını kullanman gerektiğini bildirir ve e-posta görevindeki isteği reddeder.


## Remoter v1.1

Run `powershell -NoProfile -File packaging/Build-Remoter.ps1` to compile the
Windows Forms launcher with Windows .NET Framework CSC. Run `remoterv1_1.exe`
from the repository root. The EXE uses the scripts and source files alongside
it and requires Node.js 22 or later. Keep the repository layout when copying an installation.

The local **Run goal** button accepts one to five plain-language screenshot
requests, one per line. Examples are `Take a screenshot of the project folder`
and `Save a screenshot of http://localhost:5173`. Remoter plans and checks each
capture, tries failed captures up to three times, and shows saved paths and
remaining work. **Cancel goal** stops the active capture and skips pending ones.
Goal mode supports local capture only. Use the existing manual entry points and
their approval flow for project edits, commands, or delivery.

Source is in `src/`, tests in `tests/`, launcher implementation in `scripts/`,
and the Windows build script in `packaging/`. Existing settings, OAuth files,
queues and saved results stay under their existing paths. New results are written
under the target project's `products/` directory.

- `products/goals/` contains local goal runs.
- `products/queue/<queue-id>/` contains manual queue results.
- `products/mail/<queue-id>/` contains Gmail job results.

Older `outbox/` and `.remoter-local/goals/` results remain in place. The worker
recognizes legacy outbox jobs and the Gmail bridge can finish delivering their
saved results. For a terminal launch, use `Start-Remoter.ps1`.
