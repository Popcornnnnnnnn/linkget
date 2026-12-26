package mega

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"linkget-pan/internal/engine"
)

func TestParseShareURL(t *testing.T) {
	ref, err := ParseShareURL("https://mega.nz/file/AbCdEf12#AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
	if err != nil {
		t.Fatalf("ParseShareURL modern file: %v", err)
	}
	if ref.Kind != "file" || ref.ID != "AbCdEf12" || ref.Key != "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" {
		t.Fatalf("unexpected file ref: %+v", ref)
	}

	folderRef, err := ParseShareURL("https://mega.nz/folder/Fold1234#BBBBBBBBBBBBBBBBBBBBBA/file/Child99")
	if err != nil {
		t.Fatalf("ParseShareURL modern folder: %v", err)
	}
	if folderRef.Kind != "folder" || folderRef.ID != "Fold1234" || folderRef.SubNodeID != "Child99" {
		t.Fatalf("unexpected folder ref: %+v", folderRef)
	}

	legFile, err := ParseShareURL("https://mega.co.nz/#!LegID!LegKey")
	if err != nil || legFile.Kind != "file" || legFile.ID != "LegID" {
		t.Fatalf("unexpected legacy file: %+v err=%v", legFile, err)
	}
	legFold, err := ParseShareURL("https://mega.nz/#F!FoldID!FoldKey")
	if err != nil || legFold.Kind != "folder" || legFold.ID != "FoldID" {
		t.Fatalf("unexpected legacy folder: %+v err=%v", legFold, err)
	}

	if _, err := ParseShareURL("https://example.com/file/123#key"); !errors.Is(err, ErrInvalidShareURL) {
		t.Fatalf("expected ErrInvalidShareURL for non-mega host, got %v", err)
	}
	if _, err := ParseShareURL("https://mega.nz/file/123"); !errors.Is(err, ErrInvalidShareURL) {
		t.Fatalf("expected ErrInvalidShareURL for missing key, got %v", err)
	}
}

func TestKeyFoldingAndAttributeDecrypt(t *testing.T) {
	aesKey := []byte("0123456789abcdef")
	nonce := []byte("nonce123")
	mac := []byte("mac8byte")

	packed, err := PackFileKey(aesKey, nonce, mac)
	if err != nil {
		t.Fatalf("PackFileKey: %v", err)
	}
	fk, err := FoldFileKey(packed)
	if err != nil {
		t.Fatalf("FoldFileKey: %v", err)
	}
	if !bytes.Equal(fk.AESKey, aesKey) || !bytes.Equal(fk.Nonce, nonce) || !bytes.Equal(fk.MetaMAC, mac) {
		t.Fatalf("folded key mismatch: %+v", fk)
	}

	encAttr, err := EncryptAttributes(NodeAttributes{Name: "测试视频_1080p.mp4"}, aesKey)
	if err != nil {
		t.Fatalf("EncryptAttributes: %v", err)
	}
	decAttr, err := DecryptAttributes(encAttr, aesKey)
	if err != nil {
		t.Fatalf("DecryptAttributes: %v", err)
	}
	if decAttr.Name != "测试视频_1080p.mp4" {
		t.Fatalf("got name %q, want 测试视频_1080p.mp4", decAttr.Name)
	}

	// Wrong key must fail attribute decryption
	if _, err := DecryptAttributes(encAttr, []byte("fedcba9876543210")); !errors.Is(err, ErrInvalidAttribute) {
		t.Fatalf("expected ErrInvalidAttribute with wrong key, got %v", err)
	}
}

func TestGetFileInfoDownloadDecryptAndTamperDetection(t *testing.T) {
	aesKey := []byte("mega-aes-key-128")
	nonce := []byte("iv8bytes")
	plaintext := bytes.Repeat([]byte("Mega clean-room streaming payload! "), 8000)

	var ciphertext bytes.Buffer
	metaMAC, err := engine.MegaStreamEncryptor(&ciphertext, bytes.NewReader(plaintext), aesKey, nonce)
	if err != nil {
		t.Fatalf("MegaStreamEncryptor: %v", err)
	}
	packedKey, err := PackFileKey(aesKey, nonce, metaMAC)
	if err != nil {
		t.Fatalf("PackFileKey: %v", err)
	}
	encAttr, err := EncryptAttributes(NodeAttributes{Name: "lecture.mp4"}, aesKey)
	if err != nil {
		t.Fatalf("EncryptAttributes: %v", err)
	}

	tamper := false
	var srv *httptest.Server
	srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/dl" {
			data := append([]byte(nil), ciphertext.Bytes()...)
			if tamper {
				data[len(data)/2] ^= 0xFF
			}
			_, _ = w.Write(data)
			return
		}
		_ = json.NewEncoder(w).Encode([]map[string]any{
			{
				"s":  len(plaintext),
				"at": encAttr,
				"g":  srv.URL + "/dl",
			},
		})
	}))
	defer srv.Close()

	client := NewClient(srv.Client())
	client.BaseURL = srv.URL + "/cs"

	ref, err := ParseShareURL("https://mega.nz/file/FileHandle1#" + packedKey)
	if err != nil {
		t.Fatalf("ParseShareURL: %v", err)
	}
	item, err := client.GetFileInfo(context.Background(), ref)
	if err != nil {
		t.Fatalf("GetFileInfo: %v", err)
	}
	if item.Name != "lecture.mp4" || item.ChecksumSpec.Algorithm != engine.AlgoMegaAESCTMAC {
		t.Fatalf("unexpected item: %+v", item)
	}

	tmpDir := t.TempDir()
	dst := filepath.Join(tmpDir, "lecture.mp4")
	res, err := client.DownloadAndDecrypt(context.Background(), item, dst, nil)
	if err != nil {
		t.Fatalf("DownloadAndDecrypt valid: %v", err)
	}
	if !res.Verified {
		t.Fatalf("expected verified result: %+v", res)
	}
	gotPlain, err := os.ReadFile(dst)
	if err != nil || !bytes.Equal(gotPlain, plaintext) {
		t.Fatalf("decrypted content mismatch: err=%v len=%d", err, len(gotPlain))
	}

	// Tampered ciphertext must fail MAC verification and leave no output file behind.
	tamper = true
	tamperedDst := filepath.Join(tmpDir, "tampered.mp4")
	_, err = client.DownloadAndDecrypt(context.Background(), item, tamperedDst, nil)
	if !errors.Is(err, engine.ErrMegaMACMismatch) {
		t.Fatalf("expected ErrMegaMACMismatch, got %v", err)
	}
	if _, statErr := os.Stat(tamperedDst); !os.IsNotExist(statErr) {
		t.Fatalf("expected tampered destination not to exist, got err=%v", statErr)
	}
}

func TestListFolderAndSearch(t *testing.T) {
	masterKey := []byte("folder-master-16")
	subDirKey := []byte("subdir-key-16byt")
	fileAesKey := []byte("child-file-key16")
	fileNonce := []byte("12345678")
	fileMAC := []byte("87654321")

	packedFileKey, err := PackFileKey(fileAesKey, fileNonce, fileMAC)
	if err != nil {
		t.Fatalf("PackFileKey: %v", err)
	}
	rawFileKey, _ := DecodeBase64URL(packedFileKey)
	encSubDirKey, _ := EncryptNodeKeyECB(subDirKey, masterKey)
	encFileKey, _ := EncryptNodeKeyECB(rawFileKey, masterKey)

	rootAttr, _ := EncryptAttributes(NodeAttributes{Name: "Course"}, masterKey)
	subAttr, _ := EncryptAttributes(NodeAttributes{Name: "Week1"}, subDirKey)
	fileAttr, _ := EncryptAttributes(NodeAttributes{Name: "intro_demo.mkv"}, fileAesKey)
	encRootKey, _ := EncryptNodeKeyECB(masterKey, masterKey)

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode([]map[string]any{
			{
				"f": []map[string]any{
					{"h": "root1", "p": "", "t": 1, "a": rootAttr, "k": "owner:" + encRootKey},
					{"h": "dir1", "p": "root1", "t": 1, "a": subAttr, "k": "owner:" + encSubDirKey},
					{"h": "file1", "p": "dir1", "t": 0, "s": 102400, "a": fileAttr, "k": "owner:" + encFileKey},
				},
			},
		})
	}))
	defer srv.Close()

	client := NewClient(srv.Client())
	client.BaseURL = srv.URL + "/cs"

	ref := ShareRef{Kind: "folder", ID: "root1", Key: EncodeBase64URL(masterKey)}
	items, err := client.ListFolder(context.Background(), ref)
	if err != nil {
		t.Fatalf("ListFolder: %v", err)
	}
	if len(items) != 3 {
		t.Fatalf("expected 3 items, got %d", len(items))
	}
	found, err := client.SearchFolder(context.Background(), ref, "DEMO")
	if err != nil {
		t.Fatalf("SearchFolder: %v", err)
	}
	if len(found) != 1 || found[0].Path != "Course/Week1/intro_demo.mkv" {
		t.Fatalf("unexpected search results: %+v", found)
	}
	if found[0].ChecksumSpec.Algorithm != engine.AlgoMegaAESCTMAC {
		t.Fatalf("expected mega checksum spec on file item: %+v", found[0].ChecksumSpec)
	}
}
