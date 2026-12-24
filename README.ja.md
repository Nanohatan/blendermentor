# BlenderMentor

[English](README.md) | **日本語**

![BlenderMentor Banner](images/LogoType.png)

[![Website](https://img.shields.io/badge/Website-blendermentor.org-4B8BBE?style=flat&logo=world&logoColor=white)](https://www.blendermentor.org)
[![Latest Release](https://img.shields.io/github/v/release/blendermentor/blendermentor?label=Release&color=orange)](https://github.com/blendermentor/blendermentor/releases/latest)
[![Blender](https://img.shields.io/badge/Blender-4.2%2B%20%7C%204.0%2B-E87D0D?logo=blender&logoColor=white)](https://www.blender.org/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

[🌐 公式サイト](https://www.blendermentor.org) • [📦 最新版をダウンロード (v0.5.0)](https://github.com/blendermentor/blendermentor/releases/latest) • [📖 詳しい使い方](INSTRUCTIONS.md) • [🤝 開発への参加](CONTRIBUTING.md) • [🛡️ プライバシーについて](PRIVACY.md) • [📄 ライセンス](LICENSE)

**BlenderMentor** は、Blender の画面で操作を教えてくれる AI アシスタントです。質問に答え、複雑な作業を一つずつ手順に分けて説明します。操作する場所はリアルタイムでハイライトされます。BlenderMentor があなたに代わってシーンを変更することはありません。

> ⚠️ 仕事の合間に AI を活用して開発を進めているオープンソースプロジェクトです。現在も開発中で、**GPL v3** のもとで公開しています。

作業環境に合わせて、2 通りの使い方ができます。

1. **3D ビューポートのサイドバー（N パネル）** には、今の手順とその理由、すぐに使える操作ボタンだけを表示します。
2. **BlenderMentor Console（`http://localhost:8765`）** は、サブモニターやノート PC、タブレットで使いやすい 2 列構成の Web アプリです。Blender 公式のベクターアイコン、音声入力、音量メーター、自動再接続、好みに合わせて調整できる読み上げ機能を備えています。

---

## 🚀 第1部　インストールと初期設定

Blender 4.2 以降の **エクステンション** に対応しています。Blender 4.0 以降の従来のアドオン方式でも利用できます。

### 手順 1　アドオンをダウンロードする

[リリースページ](https://github.com/blendermentor/blendermentor/releases/latest)から最新版の **`BlenderMentor-0.5.0.zip`** をダウンロードします。**展開せずに ZIP ファイルのまま**保存してください。

### 手順 2　Blender のプリファレンスを開く

Blender を起動し、左上のメニューから **編集（Edit）➔ プリファレンス（Preferences...）** を選びます。macOS では **Blender ➔ Preferences...** を選びます。

### 手順 3　アドオンをインストールする

![インストール画面](images/Installation.png)

1. プリファレンスの左側で **エクステンションを入手（Get Extensions）** を選びます。
2. 右上の歯車アイコンから **ディスクからインストール（Install from Disk...）** を選びます。
3. ダウンロードした **`BlenderMentor-0.5.0.zip`** を選び、**インストール（Install）** をクリックします。
4. Blender がファイルを展開し、ローカルリポジトリに登録して自動的に有効化します。

### 手順 4　利用する AI の API キーを用意する

![API の設定画面](images/api.png)

BlenderMentor は手元の PC で動作し、BlenderMentor へのアカウント登録は不要です。利用するサービスの API キーを自分で用意してください。

* **Google Gemini** は [Google AI Studio](https://aistudio.google.com) で無料のキーを取得できます。
* **Anthropic Claude** のキーは [Anthropic Console](https://console.anthropic.com) で取得できます。
* **DeepSeek** のキーは [DeepSeek Platform](https://platform.deepseek.com) で取得できます。
* **[Ollama](https://ollama.com)** なら API キーは不要です。手元の PC だけでオフラインでモデルを実行できます。

### 手順 5　アドオンを設定する

![アドオンの設定画面](images/setup.png)

1. Blender のプリファレンスで **BlenderMentor** の詳細を開きます。
2. **AI Provider** で **Gemini**、**Claude**、**DeepSeek**、**Ollama** のいずれかを選びます。
3. Ollama 以外では **API Key** 欄にキーを貼り付けます。入力内容は伏せ字で表示されます。
4. **Fetch Models**（フォルダーの更新アイコン）をクリックし、サービスから最新のモデル一覧を取得します。
5. 使いたいモデル（`gemini-2.5-flash` や `deepseek-chat` など）を選びます。
6. **Test Connection**（チェックマーク）をクリックし、`✓ Connection successful!` と表示されることを確認します。

> 💡 **Gemini の無料枠を使う場合**は、検索の利用制限を避けるために **Enable Web Search** のチェックを外してください。詳しくは[トラブルシューティング](#troubleshooting)をご覧ください。

---

## 🛠 第2部　2 通りの使い方

### モード 1　3D ビューポートのサイドバー（N パネル）

モデリング中も、作業画面を広く保ったまま手順を確認できます。

* **パネルを開く**　3D ビューポートで **`N`** を押し、サイドバーの **BlenderMentor** タブを選びます。
* **手順を確認する**　現在の操作を Blender 公式アイコンと短い見出しで表示します。説明欄を開くと、その設定が必要な理由を確認できます。質問するまでは移動用の矢印、手順番号、説明欄は表示されません。
* **🎙️ 音声で質問する**　四角いマイクボタンを押すか、**`Alt + ↑`** を押します。緑のリングが光っている間は、話した内容がリアルタイムで入力欄に表示されます。もう一度押すと音声入力が終了し、質問が送信されます。
* **🛑 読み上げや回答の生成を止める**　**Speaker Stop** で読み上げをすぐに停止できます。回答の生成中に **Cancel** または **`Alt + ↓`** を押すと、生成が止まり、元の質問が入力欄に戻るのですぐに編集できます。
* **文字で質問する**　入力欄に質問を入力し、**Enter** を押すか送信ボタンをクリックします。

手順ごとに次のボタンも使えます。

* **💡 Re-highlight** で操作する場所をもう一度ハイライトします。
* **❓ Ask Follow-Up** で今の手順について追加の質問をします。
* **🌐 Tutorial** で作業内容に合った Web ページや動画を検索します。

#### ⌨️ 共通キーボードショートカット

3D ビューポート、プロパティ、アウトライナー、シェーダーエディター、タイムラインなど、Blender のどのエディターでも使えます。

| Windows / Linux | macOS | 操作 |
| :--- | :--- | :--- |
| **`Alt + ↑`** | **`Option + ↑`** | 音声入力を開始し、もう一度押すと送信 |
| **`Alt + ↓`** | **`Option + ↓`** | 回答の生成や音声入力を中止し、元の質問を復元 |
| **`Alt + →`** | **`Option + →`** | 次の手順に進み、ハイライトを更新して読み上げ |
| **`Alt + ←`** | **`Option + ←`** | 前の手順に戻り、ハイライトを更新 |

---

### モード 2　BlenderMentor Console（`http://localhost:8765`）

サブモニターやノート PC、タブレットでの利用に向いています。

* **起動方法**　N パネル上部の **Start BlenderMentor** または **Console** をクリックするか、ブラウザーで **`http://localhost:8765`** を開きます。
* **ダークテーマ**　Blender に合わせた暗い背景に、角を丸めたパネルと淡いオレンジのアクセントを使っています。
* **左右の表示と幅の調整**
  * 左側には会話履歴、AI の処理状況、質問の復元ボタン、音声入力の操作ボタンが並びます。
  * 右側には手順の一覧、現在の手順とその理由を示すカード、操作ボタンが並びます。
  * 中央の境界線をドラッグすると幅を変更できます。設定は `localStorage` に自動保存され、ダブルクリックで初期値に戻ります。
* **🎨 791 個の公式ベクターアイコン**　Blender 本体と同じアイコンで、目的のツールを見つけやすくしています。
* **🎙️ 音声入力と音量メーター**　マイクの接続を検出し、入力音量を 5 本のバーでリアルタイムに表示します。
* **🔊 読み上げの設定**
  * **Title & Description**（タイトルと説明、初期設定）、**Title Only**（タイトルのみ）、**Off**（読み上げなし）から選べます。
  * 速度は **`0.8x` ～ `2.0x`** で調整でき、その場で試聴できます。声はシステムに用意された音声から選べます。
  * スピーカーの停止ボタンでいつでも読み上げを止められます。
  * 最後の手順に到達すると、画面と音声で完了をお知らせします。
* **🌐 音声機能の対応ブラウザー**　音声認識と読み上げにはブラウザーの Web API を使います。精度の高い音声入力と自然な読み上げには、**Google Chrome** や **Microsoft Edge** などの Chromium 系ブラウザーをお使いください。
* **🔄 自動再接続**　接続の中断や Blender の再起動を検出し、再試行の間隔を徐々に延ばしながらバックグラウンドで再接続します。

---

## 🎯 第3部　操作案内の仕組み

### 💡 リアルタイムのハイライト

手順に合わせて、操作するエディター領域、タブ、サイドバー、メニュー、パネル内のボタンなどを自動的にハイライトします。

### 🧠 AI によるツールの呼び出しとシーンの診断

AI は最初にアクティブオブジェクト、現在のモード、表示中のエディターといった基本情報を受け取ります。その後、必要に応じて追加の情報を調べます。

* シーンの確認には `check_addon_status`、`get_render_settings`、`get_viewport_state`、`get_object_details`、`get_world_and_lighting` などのツールを使います。
* 編集モードでの形状変更を自動的に反映し、マテリアルのシェーダーノードの接続やアニメーションのキーフレームを確認します。これにより、ビューポートの状態に合わせた回答ができます。
* Blender コミュニティで共有されている解決策や、使用中のバージョンに対応する公式ドキュメントも検索します。

### 🔍 Blender のバージョンと OS に合わせた案内

BlenderMentor は Blender の正確なバージョンと OS（macOS / Windows / Linux）を AI に伝えます。たとえば、Blender 4.2 以降のエクステンションと従来のアドオンの違いや、macOS の `Blender > Preferences` と Windows の `Edit > Preferences` の違いを踏まえて案内します。

---

<a id="troubleshooting"></a>

## 🌐 第4部　トラブルシューティングとよくある質問

### 1. 「Internet access is disabled in Blender's System Preferences」と表示される

![ネットワークエラー](images/Error_net.png)

Blender 4.2 以降では、ユーザーが明示的に許可するまでエクステンションはインターネットに接続できません。BlenderMentor もこの設定に従い、アクセスが無効な場合は API 呼び出しを停止します。

![インターネット接続の設定](images/Solution_net.png)

1. **編集 ➔ プリファレンス** を開きます。
2. 左側の **システム（System）** タブを選びます。
3. **ネットワーク（Network）** までスクロールします。
4. **インターネットアクセスを許可（Allow Internet Access）** にチェックを入れます。
5. プリファレンスを閉じ、もう一度質問します。

---

### 2. Gemini の無料枠で最初の質問から「API request limit reached」（HTTP 429）と表示される

**Enable Web Search** が有効な場合、BlenderMentor は Gemini へのリクエストに Google 検索の結果を回答の根拠として使う機能（グラウンディング）を追加します。無料枠でこの機能の利用上限が **0** のモデルでは、最初のリクエストでも `HTTP 429: Resource Exhausted (check your plan and billing details)` が返ります。

1. Blender で **編集 ➔ プリファレンス ➔ アドオン / エクステンション ➔ BlenderMentor** を開きます。
2. **Enable Web Search のチェックを外します**。
3. **`gemini-2.5-flash`** など、無料枠に残りがあるモデルを選びます。
4. もう一度質問します。Web 検索を無効にしても、シーンの確認と通常の質問は利用できます。

---

## 📘 レッスン教材（YouTube 動画からの実習と自動判定）

YouTube のチュートリアル動画と時刻付き字幕から日本語の教材を生成できます。Blender で操作すると、条件を満たしたときだけ自動で次へ進みます。セットアップ、生成コマンド、教材の書き方、テストの方法、制約は [lessons/README.ja.md](lessons/README.ja.md) にまとめています。

## 🏗 アーキテクチャと技術構成

* **Python**　Blender 付属の Python とモジュール（`bpy`、`gpu`、`urllib` など）を使います。`pip` で外部パッケージを追加する必要はありません。
* **内蔵ローカルサーバー**　スレッド対応の軽量 HTTP サーバー（`server.py`）がポート 8765 で Console と双方向通信用の REST エンドポイントを提供します。
* **GPU 描画**　Blender の `gpu` モジュールと `POST_PIXEL` 描画ハンドラーを使い、Blender 4.0 以降に対応しています。非推奨の `bgl` は使いません。
* **状態の保存**　シーン単位のカスタムプロパティ（`bpy.types.Scene`）を使い、状態を `.blend` ファイルに保存します。

---

## 🧑‍💻 開発者向けツール

プリファレンスで **Developer Mode** を有効にすると、次のテストツールが使えます。

* **Highlight Tester** では AI に問い合わせずに任意の UI 要素をハイライトできます。
* **Context Inspector** では AI に送信するシーン情報を JSON のままリアルタイムで確認できます。
* **Step Navigator Tester** ではサンプルの手順を読み込み、API クレジットを消費せずに画面の動作を確認できます。

---

## 🛡 プライバシーと透明性

* **直接接続**　リクエストは中継用のプロキシサーバーを経由せず、手元の PC から選択した AI サービスに直接送信されます。
* **API キーの保存先**　キーは手元の `AddonPreferences` にのみ保存され、`.blend` ファイルには含まれません。
* **利用状況の収集なし**　トラッキング、アクセス解析、外部へのテレメトリー送信は行いません。
* **シーンの操作はユーザー自身が行います**　BlenderMentor は手順を案内します。メッシュの変更やオブジェクトの削除など、元のデータを損なう操作を自動で行うことはありません。

---

## 📄 ライセンス

このプロジェクトは **GNU General Public License v3（GPL v3）** のもとで公開されています。詳しくは [LICENSE](LICENSE) をご覧ください。
