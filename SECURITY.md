# セキュリティポリシー

## 対象バージョン

対象は[最新の正式バージョン](https://github.com/Freedom645/Donderfolio/releases/latest)に限ります。古いバージョンをお使いの場合は最新版に更新の後、再度ご確認をお願いします。

## 脆弱性の報告方法

**アプリの脆弱性は公開の Issue や不具合の報告フォームに書かず、[非公開の報告ページ](https://github.com/Freedom645/Donderfolio/security/advisories/new)よりご報告をお願いいたします。**
なお、報告には GitHub のアカウントが必要です。報告内容は修正が公開されるまで、報告者と開発者だけが確認できます。

以下について記載してください。

- Donderfolio のバージョン（「ヘルプ」メニューの「バージョン情報」よりご確認ください）
- 再現手順と発生事象
- 関連する設定内容（「同一ネットワークからのアクセスを許可」など、関連性があると思われる項目とその設定値）

個人開発のため、返信や修正の期限はお約束できません。

たとえば、次のようなものが対象です。

- 表示ページのサーバから、見られるべきではないファイルや記録を読み取れる
- アプリの更新機能で、GitHub 上の公開プログラムとは異なるプログラムに入れ替えられる
- 細工したファイルを読み込ませると、意図しない動作をする

ゲーム画面の読み取り間違いや、アプリが動作しないなどの不具合は、[Issue](https://github.com/Freedom645/Donderfolio/issues/new/choose) や[不具合の報告フォーム](https://docs.google.com/forms/d/e/1FAIpQLSdEogpJgBfJMTsmFj_RALmdxat9ce7DA-g1d3rHQRZAyp7M-w/viewform)よりご報告ください。

## ダウンロードファイルの発行元検証

1.1.0 より後のバージョンの `Donderfolio.zip` には、本リポジトリの GitHub Actions で作成されたことを証明する署名が付与されます。
[GitHub CLI](https://cli.github.com/) があれば、以下のコマンドで確認可能です。

```
gh attestation verify Donderfolio.zip --repo Freedom645/Donderfolio
```

GitHub CLI が無い場合は、ダウンロードしたファイルが公開中のものと同じかどうかを、SHA-256 の値で確認できます。
PowerShell で以下のコマンドを実行し、表示された値を、[リリースページ](https://github.com/Freedom645/Donderfolio/releases)の同じバージョンにある `Donderfolio.zip.sha256` の値と比べてください（大文字と小文字の違いは問いません）。

```
Get-FileHash Donderfolio.zip
```

この方法で分かるのは、公開中のファイルと同じであることだけです。GitHub Actions で作成されたことまでは確認できません。
