# セキュリティについて

## 対象のバージョン

修正するのは、[最新の正式版](https://github.com/Freedom645/Donderfolio/releases/latest)だけです。古いバージョンをお使いの場合は、更新してから確かめてください。

## 脆弱性の報告

**脆弱性は、公開の Issue や不具合の報告フォームに書かず、[非公開の報告ページ](https://github.com/Freedom645/Donderfolio/security/advisories/new)から送ってください。**
報告には GitHub のアカウントが必要です。内容は、修正を公開するまで、報告した方と開発者だけが見られます。

次のことを書いてください。

- Donderfolio のバージョン（「ヘルプ」メニューの「バージョン情報」に出ます）
- 再現する手順と、起きること
- 変えた設定（「同一ネットワークからのアクセスを許可」など、関係しそうなもの）

個人で開発しているため、返信や修正の期限はお約束できません。

たとえば、次のようなものが対象です。

- 表示ページのサーバから、見せるつもりのないファイルや記録を読み取れる
- アプリの更新で、公開したものと違うプログラムに入れ替えられる
- 細工したファイルを読み込ませると、意図しないプログラムが動く

読み取りの間違いや、アプリが動かないなどの不具合は、[Issue](https://github.com/Freedom645/Donderfolio/issues/new/choose) で報告してください。

## ダウンロードした zip の確かめ方

1.1.0 より後のバージョンの `Donderfolio.zip` には、このリポジトリの GitHub Actions で作ったことの証明が付きます。
[GitHub CLI](https://cli.github.com/) があれば、次のコマンドで確かめられます。

```
gh attestation verify Donderfolio.zip --repo Freedom645/Donderfolio
```
